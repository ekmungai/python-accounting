"""The hash is recomputed on update and on soft-delete state changes (H4).

`get_hash` covers `deleted_at` and `destroyed_at`, so a state change
is visible to the hash; the session-scoped after_flush hook
recomputes the hash for any dirty Ledger, so a legitimate update,
delete, restore, or destroy keeps `is_secure` True. Erasing a Ledger
re-links its successors against the new predecessor.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import select

from python_accounting.models import (
    Account,
    Ledger,
    LineItem,
)
from python_accounting.transactions import CashSale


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
        narration="Recompute sale",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=bank.entity_id,
    )
    session.add(document)
    session.flush()
    line = LineItem(
        narration="Recompute line",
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


def test_hash_covers_soft_delete_state(session, entity, currency):
    """Changing deleted_at changes the hash, without any recompute."""
    bank, sales = _accounts(session, currency, entity)
    _post_cash_sale(session, bank, sales)
    session.commit()
    ledger = _ledgers(session, entity.id)[0]
    stored = ledger.hash

    ledger.deleted_at = datetime.now()
    assert ledger.get_hash(session.connection()) != stored
    session.rollback()


def test_legitimate_update_keeps_is_secure_true(session, entity, currency):
    """Updating a Ledger amount recomputes its hash."""
    bank, sales = _accounts(session, currency, entity)
    document = _post_cash_sale(session, bank, sales)
    session.commit()
    ledger = _ledgers(session, entity.id)[0]
    old_hash = ledger.hash

    ledger.amount = Decimal("123.0000")
    session.commit()

    assert ledger.hash != old_hash
    assert _stored_hash_matches(session, ledger)
    assert document.is_secure(session)


def test_delete_restore_destroy_change_hash_and_keep_is_secure_true(
    session, entity, currency
):
    """Each soft-delete state change recomputes the hash."""
    bank, sales = _accounts(session, currency, entity)
    document = _post_cash_sale(session, bank, sales)
    session.commit()
    ledger = _ledgers(session, entity.id)[0]

    assert session.delete(ledger) is True
    session.commit()
    deleted_hash = ledger.hash
    assert _stored_hash_matches(
        session,
        session.scalars(
            select(Ledger)
            .where(Ledger.id == ledger.id)
            .execution_options(include_deleted=True)
        ).first(),
    )
    assert document.is_secure(session)

    assert session.restore(ledger) is True
    session.commit()
    assert ledger.hash != deleted_hash
    assert _stored_hash_matches(session, ledger)
    assert document.is_secure(session)

    assert session.destroy(ledger) is True
    session.commit()
    assert ledger.hash != deleted_hash
    stored = session.scalars(
        select(Ledger)
        .where(Ledger.id == ledger.id)
        .execution_options(include_deleted=True)
    ).first()
    assert _stored_hash_matches(session, stored)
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
