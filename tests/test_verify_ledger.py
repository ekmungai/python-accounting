# tests/test_verify_ledger.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Library-level verification of the per-entity Ledger hash chain (C3, M2).

`verify_ledger` walks each Entity's chain in id order, recomputes
each hash, and reports every bad Ledger with its id, its Entity,
and the expected versus stored hash. `is_secure` is the
per-Transaction check and returns False when a Transaction has no
Ledgers at all.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import select, update

from python_accounting.config import config
from python_accounting.models import (
    Account,
    Ledger,
    LineItem,
    Transaction,
)
from python_accounting.transactions import CashSale
from python_accounting.utils.ledger_verification import (
    backfill_previous_hash_id,
    verify_ledger,
)


def _accounts(session, currency, entity):
    bank = Account(
        name="Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    sales = Account(
        name="Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([bank, sales])
    session.flush()
    return bank, sales


def _post_cash_sale(session, bank, sales, amount="100"):
    document = CashSale(
        narration="Verify sale",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=bank.entity_id,
    )
    session.add(document)
    session.flush()
    line = LineItem(
        narration="Verify line",
        account_id=sales.id,
        amount=Decimal(amount),
        entity_id=bank.entity_id,
    )
    session.add(line)
    session.flush()
    document.line_items.add(line)
    session.flush()
    document.post(session)
    return document


def _ledgers(session, entity_id):
    return session.scalars(
        select(Ledger)
        .where(Ledger.entity_id == entity_id)
        .order_by(Ledger.id)
        .execution_options(ignore_isolation=True)
    ).all()


def test_tampered_ledger_reported_by_walk(session, entity, currency):
    """Port of the live C3 probe: tampering sits undetected until the walk runs."""
    bank, sales = _accounts(session, currency, entity)
    document = _post_cash_sale(session, bank, sales)
    session.commit()
    assert document.is_secure(session)
    assert not verify_ledger(session)
    target = _ledgers(session, entity.id)[0]

    # Tamper through a raw connection, as an outside process would:
    # no hash recompute, no session involved.
    engine = session.get_bind()
    with engine.connect() as connection:
        connection.execute(
            update(Ledger)
            .where(Ledger.id == target.id)
            .values(amount=Decimal("555.00"))
        )
        connection.commit()
    session.commit()
    session.expire_all()

    # Ordinary reads succeed silently and show the tampered amount.
    reloaded = session.get(Transaction, document.id)
    assert Decimal("555.00") in [ledger.amount for ledger in reloaded.ledgers]
    assert reloaded.is_secure(session) is False

    mismatches = verify_ledger(session)
    assert len(mismatches) == 1
    mismatch = mismatches[0]
    assert mismatch.ledger_id == target.id
    assert mismatch.entity_id == entity.id
    assert mismatch.reason == "hash mismatch"
    assert mismatch.stored_hash == target.hash
    assert mismatch.expected_hash != target.hash
    assert mismatch.expected_hash == target.get_hash(session.connection())


def test_empty_ledger_transaction_is_not_secure(session, entity, currency):
    """An unposted Transaction with no Ledgers reports False."""
    bank, _ = _accounts(session, currency, entity)
    unposted = CashSale(
        narration="Unposted",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=entity.id,
    )
    assert unposted.is_secure(session) is False


def test_transaction_id_change_caught_by_entity_walk(
    session, entity, currency
):
    """A Ledger moved to another Transaction drops out of is_secure but not the walk."""
    bank, sales = _accounts(session, currency, entity)
    first = _post_cash_sale(session, bank, sales, "100")
    second = _post_cash_sale(session, bank, sales, "200")
    session.commit()
    moved = _ledgers(session, entity.id)[0]

    session.connection().execute(
        update(Ledger)
        .where(Ledger.id == moved.id)
        .values(transaction_id=second.id)
    )
    session.commit()
    session.expire_all()

    # The original Transaction no longer sees the moved Ledger.
    assert session.get(Transaction, first.id).is_secure(session) is True
    assert session.get(Transaction, second.id).is_secure(session) is False

    mismatches = verify_ledger(session)
    assert len(mismatches) == 1
    assert mismatches[0].ledger_id == moved.id
    assert mismatches[0].reason == "hash mismatch"


def test_null_hash_ledger_is_flagged(session, entity, currency):
    """A Ledger with a NULL hash is reported, with the recomputed hash as expected."""
    bank, sales = _accounts(session, currency, entity)
    _post_cash_sale(session, bank, sales)
    session.commit()
    target = _ledgers(session, entity.id)[0]

    session.connection().execute(
        update(Ledger).where(Ledger.id == target.id).values(hash=None)
    )
    session.commit()

    mismatches = verify_ledger(session)
    # The NULL row is flagged first; its successor mismatches too,
    # because its expected hash takes the predecessor's stored hash
    # as input and that hash is now NULL.
    assert len(mismatches) == 2
    assert mismatches[0].ledger_id == target.id
    assert mismatches[0].reason == "NULL hash"
    assert mismatches[0].stored_hash is None
    assert mismatches[0].expected_hash == target.get_hash(session.connection())
    assert mismatches[1].reason == "hash mismatch"


def test_predecessor_link_break_is_flagged(
    monkeypatch, session, entity, currency
):
    """A Ledger re-linked to the wrong predecessor is reported.

    The link check runs only when the chain is ``entity``: in
    ``legacy`` mode the hashes are computed from the row at ``id - 1``
    and the stored link is not part of the hash.
    """
    monkeypatch.setitem(config.hashing, "chain", "entity")
    bank, sales = _accounts(session, currency, entity)
    _post_cash_sale(session, bank, sales, "100")
    _post_cash_sale(session, bank, sales, "200")
    session.commit()
    ledgers = _ledgers(session, entity.id)
    assert len(ledgers) == 4
    assert ledgers[2].previous_hash_id == ledgers[1].id

    session.connection().execute(
        update(Ledger)
        .where(Ledger.id == ledgers[2].id)
        .values(previous_hash_id=None)
    )
    session.commit()

    mismatches = verify_ledger(session)
    assert len(mismatches) == 1
    assert mismatches[0].ledger_id == ledgers[2].id
    assert mismatches[0].reason == "predecessor link broken"


def test_clean_ledger_verifies_with_zero_mismatches(
    session, entity, currency
):
    """A clean chain verifies, for one Entity and for all Entities."""
    bank, sales = _accounts(session, currency, entity)
    _post_cash_sale(session, bank, sales, "100")
    _post_cash_sale(session, bank, sales, "200")
    session.commit()

    assert not verify_ledger(session)
    assert not verify_ledger(session, entity_id=entity.id)
    assert not verify_ledger(session, entity_id=entity.id + 999)


def test_backfill_is_verifiable_before_commit(monkeypatch, session, entity, currency):
    """After a backfill, a walk in the same session sees the filled links."""
    monkeypatch.setitem(config.hashing, "chain", "entity")
    bank, sales = _accounts(session, currency, entity)
    for amount in ("100", "200"):
        _post_cash_sale(session, bank, sales, amount)
    session.commit()
    # Simulate rows written before the link was recorded.
    session.connection().execute(update(Ledger).values(previous_hash_id=None))
    session.commit()
    ledgers = _ledgers(session, entity.id)  # held, as a caller holding them would
    assert len(verify_ledger(session)) == 3

    assert backfill_previous_hash_id(session) == 3

    assert not verify_ledger(session)
    assert ledgers[1].previous_hash_id == ledgers[0].id
