"""The library never commits the caller's session (H3).

Posting, deleting, restoring, destroying, setting the Reporting
Period, and running the reporting-period repair all flush but do not
commit. The caller owns the transaction and must commit when its unit
of work is complete. Each test below proves one of those calls does
not commit: work done before the call is still rolled back afterwards.
"""

from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from python_accounting.database.session import get_session
from python_accounting.models import (
    Account,
    Currency,
    Entity,
    Ledger,
    LineItem,
)
from python_accounting.transactions import CashSale, JournalEntry
from python_accounting.utils.reporting_period_repair import (
    Findings,
    repair,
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
        narration="No-commit sale",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=bank.entity_id,
    )
    session.add(document)
    session.flush()
    line = LineItem(
        narration="No-commit line",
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


def _ledgers_for(session, transaction_id):
    return session.scalars(
        select(Ledger).where(Ledger.transaction_id == transaction_id)
    ).all()


def test_failed_compound_posting_leaves_nothing_committed(
    session, entity, currency
):
    """A compound posting that fails part-way leaves nothing persisted."""
    main = Account(
        name="Main",
        account_type=Account.AccountType.INVENTORY,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    second = Account(
        name="Second",
        account_type=Account.AccountType.CONTRA_ASSET,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    third = Account(
        name="Third",
        account_type=Account.AccountType.CONTROL,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    fourth = Account(
        name="Fourth",
        account_type=Account.AccountType.RECONCILIATION,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([main, second, third, fourth])
    session.flush()
    transaction = JournalEntry(
        narration="Compound no-commit test",
        transaction_date=datetime.now(),
        account_id=main.id,
        entity_id=entity.id,
        credited=False,
        main_account_amount=25,
        compound=True,
    )
    session.add(transaction)
    session.commit()
    lines = [
        LineItem(
            narration="Line one",
            account_id=second.id,
            amount=100,
            credited=True,
            entity_id=entity.id,
        ),
        LineItem(
            narration="Line two",
            account_id=third.id,
            amount=150,
            entity_id=entity.id,
        ),
        LineItem(
            narration="Line three",
            account_id=fourth.id,
            amount=75,
            credited=True,
            entity_id=entity.id,
        ),
    ]
    session.add_all(lines)
    session.flush()
    transaction.line_items.update(lines)
    session.add(transaction)
    session.flush()

    transaction.post(session)
    # The caller's unit of work fails after posting.
    with pytest.raises(RuntimeError):
        raise RuntimeError("simulated later failure")
    session.rollback()

    assert _ledgers_for(session, transaction.id) == []
    assert not transaction.is_posted


def test_posting_does_not_commit_unrelated_pending_work(
    session, entity, currency
):
    """Posting never commits work the caller had pending."""
    bank, sales = _accounts(session, currency, entity)
    pending = Account(
        name="Pending",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(pending)
    document = _post_cash_sale(session, bank, sales)
    session.rollback()

    assert session.get(Account, pending.id) is None
    assert _ledgers_for(session, document.id) == []


def test_adding_an_entity_does_not_commit_the_session(
    session, engine, entity, currency
):
    """Adding a record in a new year no longer commits the session.

    Adding the first object to a fresh session sets the Reporting
    Period through a listener, which used to end in a commit (issue
    #48). Now the entity and its period are only flushed, so a
    rollback removes both.
    """
    fresh = get_session(engine)
    new_entity = Entity(name="Fresh Entity")
    fresh.add(new_entity)
    fresh.rollback()

    assert (
        fresh.scalars(
            select(Entity).where(Entity.name == "Fresh Entity")
        ).all()
        == []
    )
    fresh.close()


def test_delete_does_not_commit(session, entity, currency):
    """Deleting a record does not commit unrelated pending work."""
    spare = Currency(name="Spare", code="SPR", entity_id=entity.id)
    session.add(spare)
    session.commit()
    pending = Account(
        name="Pending",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(pending)

    assert session.delete(spare) is True
    session.rollback()

    assert session.get(Account, pending.id) is None
    assert session.get(Currency, spare.id) is not None
    assert session.get(Currency, spare.id).deleted_at is None


def test_restore_does_not_commit(session, entity, currency):
    """Restoring a record does not commit unrelated pending work."""
    spare = Currency(name="Spare", code="SPR", entity_id=entity.id)
    session.add(spare)
    session.commit()
    session.delete(spare)
    session.flush()
    pending = Account(
        name="Pending",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(pending)

    assert session.restore(spare) is True
    session.rollback()

    assert session.get(Account, pending.id) is None
    assert session.get(Currency, spare.id) is not None
    assert session.get(Currency, spare.id).deleted_at is None


def test_destroy_does_not_commit(session, entity, currency):
    """Destroying a record does not commit unrelated pending work."""
    spare = Currency(name="Spare", code="SPR", entity_id=entity.id)
    session.add(spare)
    session.commit()
    pending = Account(
        name="Pending",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(pending)

    assert session.destroy(spare) is True
    session.rollback()

    assert session.get(Account, pending.id) is None
    assert session.get(Currency, spare.id) is not None
    assert session.get(Currency, spare.id).destroyed_at is None


def test_repair_does_not_commit(session, entity, currency):
    """The repair tool does not commit unrelated pending work."""
    pending = Account(
        name="Pending",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(pending)

    assert repair(session, Findings()) == 0
    session.rollback()

    assert session.get(Account, pending.id) is None
