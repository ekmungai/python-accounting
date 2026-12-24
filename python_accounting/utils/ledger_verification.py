# utils/ledger_verification.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Verification of the per-entity Ledger hash chain.

``verify_ledger`` walks each Entity's chain in id order, recomputes
each hash from the stored fields and the predecessor's stored hash
(the same recomputation ``Transaction.is_secure`` performs), and
reports every Ledger that fails. Run it explicitly after a restore,
before a close, or on a schedule. It is not run on every read or
every commit, and it writes nothing.

``backfill_previous_hash_id`` fills the stored predecessor link for
rows written before the link was recorded (the column is nullable,
so existing rows keep verifying without it). It changes no hash.
"""

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.orm import selectinload

from python_accounting.config import config
from python_accounting.models import Balance, Ledger, LineItem, Transaction


@dataclass(frozen=True)
class LedgerMismatch:
    """One Ledger that failed the verification walk."""

    ledger_id: int
    """(int): The id of the Ledger that failed verification."""
    entity_id: int
    """(int): The Entity whose chain the Ledger belongs to."""
    expected_hash: str
    """(str): The hash recomputed from the stored fields and the
    predecessor's stored hash."""
    stored_hash: str | None
    """(str, optional): The hash stored on the Ledger, None when the
    Ledger has no hash."""
    reason: str
    """(str): Why the Ledger failed: ``"NULL hash"``, ``"predecessor
    link broken"``, ``"hash mismatch"``, or ``"deleted"``: its hash
    verifies, but it is marked deleted, so the reports leave it out."""


@dataclass(frozen=True)
class TransactionMismatch:
    """A posted Transaction whose Ledgers do not add up."""

    transaction_id: int
    """(int): The id of the Transaction."""
    entity_id: int
    """(int): The Entity the Transaction belongs to."""
    reason: str
    """(str): ``"unbalanced"`` when its debits and credits differ, or
    ``"differs from document"`` when the amount posted to its main
    Account is not the Transaction's amount."""


@dataclass(frozen=True)
class LedgerCheckpoint:
    """The state of an Entity's Ledgers at one time, to verify against later."""

    entity_id: int
    """(int): The Entity whose Ledgers were counted."""
    ledger_id: int
    """(int): The id of the last Ledger, 0 if there were none."""
    count: int
    """(int): The number of Ledgers."""
    digest: str
    """(str): A SHA-256 digest of the ids and hashes of the Ledgers."""


def verify_ledger(session, entity_id=None) -> list[LedgerMismatch]:
    """Verify the per-entity Ledger hash chain.

    Walks each Entity's Ledgers in id order, recomputing each hash
    from the stored fields and the predecessor's stored hash (the
    same recomputation ``Transaction.is_secure`` performs), and
    compares it with the stored hash. The stored
    ``previous_hash_id`` is checked against the actual predecessor
    in id order, so a Ledger moved to another Transaction or
    re-linked by hand is caught even though it still sits in its
    Entity's chain. A Ledger with a NULL hash is flagged, as is a
    break in the predecessor link. The first Ledger of an Entity
    must have no predecessor. A Ledger marked deleted or destroyed
    is flagged too: nothing in the library deletes one.

    The walk cannot see Ledgers removed from the end of the chain,
    as nothing follows them. ``ledger_checkpoint`` and
    ``verify_checkpoint`` find those, and ``verify_transactions``
    checks that what is left adds up.

    The predecessor-link check runs only when the chain is
    ``entity``: in ``legacy`` mode the hashes are computed from the
    row at ``id - 1`` and the stored link is not part of the hash,
    so a legacy database whose rows were written before the link
    was recorded is not flagged for links it never stored. The
    hash check runs in both modes.

    A plain tamper (fields changed, hash untouched) mismatches only
    the tampered row: the successors' stored hashes still match a
    recomputation from the predecessor's unchanged stored hash. A
    forge (fields changed and the hash recomputed with the shipped
    salt) verifies on its own row but mismatches its immediate
    successor, whose stored hash commits to the predecessor's
    original hash. Either way the walk reports the bad row.

    A NULL hash also mismatches its immediate successor, whose
    expected hash takes the predecessor's stored hash as input.
    That is the same recomputation ``Transaction.is_secure``
    performs, so the walk and the per-Transaction check agree about
    which rows fail.

    Run this explicitly after a restore, before a close, or on a
    schedule. It is not run on every read or every commit, and it
    writes nothing.

    Args:
        session (Session): The accounting session to verify with.
        entity_id (int, optional): Verify only this Entity. When
            omitted, every Entity is verified.

    Returns:
        list of LedgerMismatch: One entry per Ledger that failed,
        in Entity and id order. An empty list means the chain
        verifies.
    """
    connection = session.connection()
    check_link = config.hashing.get("chain", "legacy") == "entity"
    query = select(Ledger).order_by(Ledger.entity_id, Ledger.id)
    if entity_id is not None:
        query = query.where(Ledger.entity_id == entity_id)
    ledgers = (
        session.scalars(
            query.execution_options(ignore_isolation=True, include_deleted=True)
        ).all()
    )

    mismatches = []
    previous_by_entity = {}
    for ledger in ledgers:
        previous = previous_by_entity.get(ledger.entity_id)
        expected_previous_id = previous.id if previous else None
        expected = ledger.get_hash(connection, previous=previous)
        if ledger.hash is None:
            reason = "NULL hash"
        elif check_link and ledger.previous_hash_id != expected_previous_id:
            reason = "predecessor link broken"
        elif expected != ledger.hash:
            reason = "hash mismatch"
        elif ledger.deleted_at is not None or ledger.destroyed_at is not None:
            reason = "deleted"
        else:
            reason = None
        if reason is not None:
            mismatches.append(
                LedgerMismatch(
                    ledger_id=ledger.id,
                    entity_id=ledger.entity_id,
                    expected_hash=expected,
                    stored_hash=ledger.hash,
                    reason=reason,
                )
            )
        previous_by_entity[ledger.entity_id] = ledger

    return mismatches


def backfill_previous_hash_id(session, entity_id=None) -> int:
    """Fill the stored predecessor link for rows that lack it.

    Walks each Entity's Ledgers in id order and records the id of
    the previous Ledger of the same Entity in ``previous_hash_id``
    wherever it is NULL. No hash is changed: the link is a record
    of the chain, not an input to the hash. Run once after upgrading
    a database whose rows were written before the link was recorded,
    so the verification walk's link check passes on old rows.

    Args:
        session (Session): The accounting session to backfill with.
        entity_id (int, optional): Backfill only this Entity. When
            omitted, every Entity is backfilled.

    Returns:
        int: The number of Ledgers whose link was filled.

    Note:
        This function flushes but does not commit; the caller must
        commit.
    """
    connection = session.connection()
    query = select(Ledger).order_by(Ledger.entity_id, Ledger.id)
    if entity_id is not None:
        query = query.where(Ledger.entity_id == entity_id)
    ledgers = (
        session.scalars(
            query.execution_options(ignore_isolation=True, include_deleted=True)
        ).all()
    )

    filled = 0
    previous_by_entity = {}
    for ledger in ledgers:
        previous = previous_by_entity.get(ledger.entity_id)
        expected_previous_id = previous.id if previous else None
        if ledger.previous_hash_id is None and expected_previous_id is not None:
            connection.execute(
                update(Ledger)
                .where(Ledger.id == ledger.id)
                .values(previous_hash_id=expected_previous_id)
            )
            # Written through Core: expire the loaded value, so the
            # session reads the new link before the commit.
            session.expire(ledger, ["previous_hash_id"])
            filled += 1
        previous_by_entity[ledger.entity_id] = ledger

    return filled


def _posted_totals(session, entity_id) -> tuple:
    """What the Ledgers of each Transaction add up to, debits positive.

    Returns:
        tuple: The totals by Transaction id, in its currency and in the
        reporting currency, which are 0 when it balances, and the amounts
        by Transaction id and Account id.
    """
    query = select(
        Ledger.transaction_id,
        Ledger.post_account_id,
        Ledger.entry_type,
        func.sum(Ledger.amount),
        func.sum(Ledger.local_amount),
    ).group_by(Ledger.transaction_id, Ledger.post_account_id, Ledger.entry_type)
    if entity_id is not None:
        query = query.where(Ledger.entity_id == entity_id)

    totals = defaultdict(lambda: [Decimal(0), Decimal(0)])
    accounts = defaultdict(Decimal)
    for transaction_id, account_id, entry_type, *sums in session.execute(
        query.execution_options(ignore_isolation=True)
    ):
        sign = 1 if entry_type == Balance.BalanceType.DEBIT else -1
        # SQLite adds amounts as floats
        amount, local = (sign * round(Decimal(value), 4) for value in sums)
        totals[transaction_id][0] += amount
        totals[transaction_id][1] += local
        accounts[transaction_id, account_id] += amount
    return totals, accounts


def verify_transactions(session, entity_id=None) -> list[TransactionMismatch]:
    """Verify that the Ledgers of each posted Transaction add up.

    The debits and credits must be equal, in the Transaction's
    currency and in the reporting currency, and the amount posted to
    the main Account must be the amount of the Transaction. This finds
    a Ledger that was removed or added, even where the hash chain
    cannot tell, and a Line Item or Tax changed after posting.
    Ledgers marked deleted are left out, as in the reports.

    Args:
        session (Session): The accounting session to verify with.
        entity_id (int, optional): Verify only this Entity. When
            omitted, every Entity is verified.

    Returns:
        list of TransactionMismatch: One entry per Transaction that
        does not add up, in id order.
    """
    totals, main_accounts = _posted_totals(session, entity_id)
    documents = select(Transaction).order_by(Transaction.id)
    if entity_id is not None:
        documents = documents.where(Transaction.entity_id == entity_id)

    mismatches = []
    for transaction in session.scalars(
        documents.where(Transaction.ledgers.any())
        .options(selectinload(Transaction.line_items).selectinload(LineItem.tax))
        .execution_options(ignore_isolation=True, include_deleted=True)
    ):
        posted = main_accounts[transaction.id, transaction.account_id]
        expected = (
            transaction.main_account_amount
            if transaction.compound
            else transaction.amount
        )
        if any(totals[transaction.id]):
            reason = "unbalanced"
        elif posted != (-expected if transaction.credited else expected):
            reason = "differs from document"
        else:
            continue
        mismatches.append(
            TransactionMismatch(transaction.id, transaction.entity_id, reason)
        )
    return mismatches


def ledger_checkpoint(session, entity_id=None, *, up_to=None) -> LedgerCheckpoint:
    """Record the state of an Entity's Ledgers, to verify against later.

    Take one after closing a period or with each backup, and keep it
    somewhere the database's users cannot change: the hash chain shows
    that the Ledgers present are consistent, but only a record kept
    elsewhere shows that the latest ones are still there, or that the
    chain was not computed again. ``dataclasses.asdict`` turns it into
    a dict to store as JSON.

    Args:
        session (Session): The accounting session.
        entity_id (int, optional): The Entity whose Ledgers to count.
            Defaults to the session's Entity.
        up_to (int, optional): Count only the Ledgers up to this id.

    Returns:
        LedgerCheckpoint: The last Ledger, the count and the digest.
    """
    entity_id = session.entity.id if entity_id is None else entity_id
    query = (
        select(Ledger.id, Ledger.hash)
        .where(Ledger.entity_id == entity_id)
        .order_by(Ledger.id)
    )
    if up_to is not None:
        query = query.where(Ledger.id <= up_to)
    digest = hashlib.sha256()
    count = last_id = 0
    for last_id, hash_ in session.execute(
        query.execution_options(ignore_isolation=True, include_deleted=True)
    ):
        digest.update(f"{last_id},{hash_};".encode())
        count += 1
    return LedgerCheckpoint(entity_id, last_id, count, digest.hexdigest())


def verify_checkpoint(session, checkpoint: LedgerCheckpoint) -> bool:
    """Whether the Ledgers counted in a checkpoint are all still there, unchanged.

    Ledgers posted since do not matter. Run ``verify_ledger`` as well:
    the checkpoint compares stored hashes, and the walk checks that the
    hashes match the Ledgers. Erasing a Ledger or re-hashing changes
    the hashes, so take a new checkpoint after either.

    Args:
        session (Session): The accounting session to verify with.
        checkpoint (LedgerCheckpoint): The checkpoint taken earlier.

    Returns:
        bool: True if nothing up to the checkpoint has changed.
    """
    return (
        ledger_checkpoint(
            session, checkpoint.entity_id, up_to=checkpoint.ledger_id
        )
        == checkpoint
    )
