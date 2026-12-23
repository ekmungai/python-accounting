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

from dataclasses import dataclass

from sqlalchemy import select, update

from python_accounting.config import config
from python_accounting.models import Ledger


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
    link broken"``, or ``"hash mismatch"``."""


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
    must have no predecessor.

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
