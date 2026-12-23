# tests/test_dml_listener_guard.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Core DML issued through an AccountingSession must not crash in the
entity filter listener (N1).

The ``do_orm_execute`` listener reads
``execute_state.statement.column_descriptions`` without checking the
statement kind. Core ``Update`` and ``Delete`` objects have no
``column_descriptions``, so any Core DML through the session raised
``AttributeError`` before reaching the database.
"""

from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from python_accounting.database.session import get_session
from python_accounting.models import Account, Currency, Entity, Ledger, LineItem
from python_accounting.transactions import CashSale


def _post_cash_sale(session, bank, sales, amount="100"):
    """Post a single-line CashSale through the given session; returns it."""
    document = CashSale(
        narration="DML guard sale",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=bank.entity_id,
    )
    session.add(document)
    session.flush()
    line = LineItem(
        narration="DML guard line",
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


def test_core_update_through_session(session, entity, currency):
    """A Core update through the session completes instead of crashing."""
    bank, sales = _accounts(session, currency, entity)
    document = _post_cash_sale(session, bank, sales)
    session.commit()
    ledger = session.scalars(
        select(Ledger).where(Ledger.transaction_id == document.id)
    ).first()

    session.execute(
        update(Ledger)
        .where(Ledger.id == ledger.id)
        .values(amount=Decimal("100.0000"))
    )
    session.commit()

    assert session.get(Ledger, ledger.id).amount == Decimal("100.0000")


def test_core_delete_through_session(session, entity, currency):
    """A Core delete through the session completes instead of crashing."""
    bank, sales = _accounts(session, currency, entity)
    document = _post_cash_sale(session, bank, sales)
    session.commit()
    # Delete the last Ledger of the transaction: the first Ledger is
    # the second one's predecessor, and the previous_hash_id foreign
    # key has no ON DELETE rule, so the database refuses a delete
    # that would break the chain. Deleting the last row exercises
    # the Core delete path without touching the link.
    ledger = session.scalars(
        select(Ledger)
        .where(Ledger.transaction_id == document.id)
        .order_by(Ledger.id.desc())
    ).first()

    session.execute(delete(Ledger).where(Ledger.id == ledger.id))
    session.commit()

    assert session.get(Ledger, ledger.id) is None


def test_core_delete_of_predecessor_is_refused(
    session, engine, entity, currency
):
    """A Core delete of a Ledger that is another's predecessor is refused.

    The previous_hash_id foreign key has no ON DELETE rule by design:
    the database refuses a delete that would break the chain, and the
    supported route is the library's erase, which re-links the
    successor first. SQLite does not enforce foreign keys, so this
    runs on MySQL and PostgreSQL only.
    """
    if engine.dialect.name == "sqlite":
        pytest.skip("SQLite does not enforce foreign key constraints")
    bank, sales = _accounts(session, currency, entity)
    document = _post_cash_sale(session, bank, sales)
    session.commit()
    ledger = session.scalars(
        select(Ledger).where(Ledger.transaction_id == document.id)
    ).first()

    with pytest.raises(IntegrityError):
        session.execute(delete(Ledger).where(Ledger.id == ledger.id))
        session.commit()
    session.rollback()


def test_core_select_through_session_still_applies_entity_filter(
    session, engine, entity, currency
):
    """A Core SELECT through the session still sees only its own entity."""
    bank, sales = _accounts(session, currency, entity)
    _post_cash_sale(session, bank, sales)
    session.commit()

    other_session = get_session(engine)
    other_entity = Entity(name="Other Entity")
    other_session.add(other_entity)
    other_session.commit()
    other_currency = Currency(
        name="Euros", code="EUR", entity_id=other_entity.id
    )
    other_session.add(other_currency)
    other_session.commit()
    other_bank, other_sales = _accounts(
        other_session, other_currency, other_entity
    )
    _post_cash_sale(other_session, other_bank, other_sales, amount="50")
    other_session.commit()
    other_session.close()

    rows = session.execute(select(Ledger)).scalars().all()
    assert rows, "the session's own ledgers must be visible"
    assert {row.entity_id for row in rows} == {entity.id}


def _bank_for_other_entity(engine):
    """Create a second Entity with its own Bank account; return its ids."""
    other_session = get_session(engine)
    other_entity = Entity(name="Other Entity")
    other_session.add(other_entity)
    other_session.commit()
    other_currency = Currency(
        name="Euros", code="EUR", entity_id=other_entity.id
    )
    other_session.add(other_currency)
    other_session.commit()
    other_bank = Account(
        name="Bank",
        description="other entity bank",
        account_type=Account.AccountType.BANK,
        currency_id=other_currency.id,
        entity_id=other_entity.id,
    )
    other_session.add(other_bank)
    other_session.commit()
    ids = (other_entity.id, other_bank.id)
    other_session.close()
    return ids


def test_core_update_leaves_other_entity_untouched(
    session, engine, entity, currency
):
    """A bulk UPDATE in one Entity's session changes only its own rows."""
    bank, _ = _accounts(session, currency, entity)
    bank.description = "own bank"
    session.commit()
    other_entity_id, other_bank_id = _bank_for_other_entity(engine)

    session.entity = session.get(Entity, entity.id)
    result = session.execute(
        update(Account)
        .where(Account.name == "Bank")
        .values(description="changed by A's session")
    )
    session.commit()

    assert result.rowcount == 1
    assert session.get(Account, bank.id).description == (
        "changed by A's session"
    )
    other_session = get_session(engine)
    other_session.entity = other_session.get(Entity, other_entity_id)
    assert other_session.get(Account, other_bank_id).description == (
        "other entity bank"
    )
    other_session.close()


def test_core_delete_leaves_other_entity_untouched(
    session, engine, entity, currency
):
    """A bulk DELETE in one Entity's session deletes only its own rows."""
    bank, _ = _accounts(session, currency, entity)
    session.commit()
    bank_id = bank.id
    entity_id = entity.id
    other_entity_id, other_bank_id = _bank_for_other_entity(engine)

    session.entity = session.get(Entity, entity.id)
    result = session.execute(delete(Account).where(Account.name == "Bank"))
    session.commit()

    assert result.rowcount == 1
    session.expunge_all()
    session.entity = session.get(Entity, entity_id)
    assert session.get(Account, bank_id) is None
    other_session = get_session(engine)
    other_session.entity = other_session.get(Entity, other_entity_id)
    assert other_session.get(Account, other_bank_id) is not None
    other_session.close()
