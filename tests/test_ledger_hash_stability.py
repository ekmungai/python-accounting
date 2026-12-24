# tests/test_ledger_hash_stability.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""A posted Ledger keeps its hash; erasing re-links the chain (H4).

A posted Ledger's hash is never recomputed on an edit: an ORM edit
to a posted Ledger leaves the stored hash untouched, so the edit
fails verification instead of being re-signed. Erasing a Ledger
re-links its successors against the new predecessor and rehashes
the tail, without touching any successor's ``updated_at``. Erasing
the last Ledger of an Entity has no successors, so nothing is
rehashed.
"""

from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from python_accounting.config import config
from python_accounting.exceptions import PostedTransactionError
from python_accounting.models import (
    Account,
    Ledger,
    LineItem,
    Recyclable,
    Recycled,
)
from python_accounting.transactions import CashSale
from python_accounting.utils.ledger_verification import verify_ledger

FROZEN = datetime(2020, 1, 1)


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
        narration="Stability sale",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=bank.entity_id,
    )
    session.add(document)
    session.flush()
    line = LineItem(
        narration="Stability line",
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


def _stored_hash_matches(session, ledger):
    """The stored hash equals a fresh recomputation from the database."""
    session.expire(ledger)
    return ledger.hash == ledger.get_hash(session.connection())


def test_orm_edit_fails_verification(session, entity, currency):
    """An ORM edit to a posted Ledger is not re-signed.

    The review's example: change a posted Ledger's amount to
    999999 through the library. The stored hash must stay exactly
    as posted, so the edit fails verification instead of being
    given a fresh hash.
    """
    bank, sales = _accounts(session, currency, entity)
    document = _post_cash_sale(session, bank, sales)
    session.commit()
    ledger = _ledgers(session, entity.id)[0]
    stored_hash = ledger.hash
    assert document.is_secure(session)

    ledger.amount = Decimal("999999")
    session.commit()

    session.expire_all()
    assert session.get(Ledger, ledger.id).hash == stored_hash
    assert document.is_secure(session) is False
    mismatches = verify_ledger(session)
    assert len(mismatches) == 1
    assert mismatches[0].ledger_id == ledger.id
    assert mismatches[0].reason == "hash mismatch"


def _stored_ledger(session, ledger_id):
    """A Ledger row even when it is soft-deleted or destroyed."""
    return session.scalars(
        select(Ledger)
        .where(Ledger.id == ledger_id)
        .execution_options(include_deleted=True)
    ).first()


def test_delete_restore_destroy_keep_hash_and_is_secure(
    session, entity, currency
):
    """Soft-delete state changes neither rehash nor break verification.

    The hash input does not cover ``deleted_at`` or
    ``destroyed_at``, so deleting, restoring, or destroying a Ledger
    leaves its stored hash exactly as posted, and the Transaction
    still verifies.
    """
    bank, sales = _accounts(session, currency, entity)
    document = _post_cash_sale(session, bank, sales)
    session.commit()
    ledger = _ledgers(session, entity.id)[0]
    stored_hash = ledger.hash
    ledger_id = ledger.id

    # The session refuses to delete or destroy a Ledger, so the marks are set by hand, as
    # rows deleted before it did carry them.
    with pytest.raises(PostedTransactionError):
        session.delete(ledger)
    with pytest.raises(PostedTransactionError):
        session.destroy(ledger)
    ledger.deleted_at = datetime.now(timezone.utc)
    ledger.history.append(Recycled(recycled_id=ledger.id, entity_id=entity.id))
    session.commit()
    assert _stored_ledger(session, ledger_id).hash == stored_hash
    assert document.is_secure(session)

    assert session.restore(ledger) is True
    session.commit()
    assert _stored_ledger(session, ledger_id).hash == stored_hash
    assert document.is_secure(session)

    ledger.destroyed_at = datetime.now(timezone.utc)
    session.commit()
    assert _stored_ledger(session, ledger_id).hash == stored_hash
    assert document.is_secure(session)


def test_erase_middle_ledger_keeps_successor_verifiable(
    session, entity, currency
):
    """Erasing a middle Ledger re-links its successor to the new predecessor."""
    bank, sales = _accounts(session, currency, entity)
    documents = [
        _post_cash_sale(session, bank, sales, amount) for amount in ("100", "200", "150")
    ]
    session.commit()
    ledgers = _ledgers(session, entity.id)
    assert len(ledgers) == 6
    victim = ledgers[2]
    successor = ledgers[3]
    expected_predecessor = victim.previous_hash_id
    assert expected_predecessor == ledgers[1].id

    assert session.erase(victim) is True
    session.commit()

    session.expire_all()
    remaining = _ledgers(session, entity.id)
    assert len(remaining) == 5
    assert [row.id for row in remaining] == [
        row.id for row in ledgers if row.id != victim.id
    ]
    new_successor = session.get(Ledger, successor.id)
    assert new_successor.previous_hash_id == expected_predecessor
    assert _stored_hash_matches(session, new_successor)
    for row in remaining:
        assert _stored_hash_matches(session, row)
    for document in documents:
        assert document.is_secure(session)


def test_erase_chain_head_leaves_verifiable_chain(session, entity, currency):
    """Erasing the chain head leaves the next Ledger as the new head."""
    bank, sales = _accounts(session, currency, entity)
    documents = [
        _post_cash_sale(session, bank, sales, amount) for amount in ("100", "200")
    ]
    session.commit()
    ledgers = _ledgers(session, entity.id)
    assert len(ledgers) == 4

    assert session.erase(ledgers[0]) is True
    session.commit()

    session.expire_all()
    remaining = _ledgers(session, entity.id)
    assert len(remaining) == 3
    assert remaining[0].previous_hash_id is None
    for row in remaining:
        assert _stored_hash_matches(session, row)
    for document in documents:
        assert document.is_secure(session)


def test_erase_last_ledger_has_no_successors(session, entity, currency):
    """Erasing the last Ledger of an Entity raises no error.

    The erase rehashes the successor tail; when the erased Ledger
    is the last one there is no tail, so the rehash is skipped
    rather than indexing into an empty list.
    """
    bank, sales = _accounts(session, currency, entity)
    document = _post_cash_sale(session, bank, sales)
    session.commit()
    ledgers = _ledgers(session, entity.id)
    assert len(ledgers) == 2
    last = ledgers[1]

    assert session.erase(last) is True
    session.commit()

    session.expire_all()
    remaining = _ledgers(session, entity.id)
    assert len(remaining) == 1
    assert remaining[0].id == ledgers[0].id
    assert _stored_hash_matches(session, remaining[0])
    assert document.is_secure(session)
    assert not verify_ledger(session)


def test_erase_does_not_change_successor_updated_at(
    session, entity, currency
):
    """Erasing a Ledger leaves its successors' updated_at untouched.

    The tail rehash writes only the hash and the predecessor link:
    one edit must not mark the whole history after it as modified.
    """
    bank, sales = _accounts(session, currency, entity)
    _post_cash_sale(session, bank, sales, "100")
    _post_cash_sale(session, bank, sales, "200")
    session.commit()
    ledgers = _ledgers(session, entity.id)
    assert len(ledgers) == 4
    victim = ledgers[1]
    successor = ledgers[2]
    session.connection().execute(
        update(Recyclable.__table__)
        .where(Recyclable.__table__.c.id == successor.id)
        .values(updated_at=FROZEN)
    )
    session.commit()

    assert session.erase(victim) is True
    session.commit()

    session.expire_all()
    assert session.get(Ledger, successor.id).updated_at == FROZEN
    assert not verify_ledger(session)


def test_erase_is_verifiable_before_commit(monkeypatch, session, entity, currency):
    """After an erase, a check in the same session sees the rehashed tail.

    The tail is rewritten through Core, so the Ledgers the session already holds
    must not keep their old hashes and links until the commit.
    """
    monkeypatch.setitem(config.hashing, "chain", "entity")
    bank, sales = _accounts(session, currency, entity)
    documents = [
        _post_cash_sale(session, bank, sales, amount) for amount in ("100", "200", "300")
    ]
    session.commit()
    ledgers = _ledgers(session, entity.id)  # held, as a caller holding them would

    assert session.erase(ledgers[1]) is True

    assert not verify_ledger(session)
    for document in documents[1:]:
        assert document.is_secure(session)
    assert ledgers[2].previous_hash_id == ledgers[0].id
