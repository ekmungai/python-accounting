# tests/test_async_session.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""The accounting session works under asyncio."""

import asyncio
from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy.pool import StaticPool

from python_accounting.database.session import AccountingSession, get_async_session
from python_accounting.exceptions import PostedTransactionError
from python_accounting.models import Account, Base, Currency, Entity, LineItem
from python_accounting.reports import IncomeStatement
from python_accounting.transactions import CashSale

pytest.importorskip("aiosqlite")
pytest.importorskip("greenlet")


def _record_sale(session, amount):
    """An ordinary function using the accounting session."""
    entity = Entity(name="Async Entity")
    session.add(entity)
    session.flush()
    currency = Currency(name="US Dollars", code="USD", entity_id=entity.id)
    session.add(currency)
    session.flush()
    bank, sales = (
        Account(name=kind.value, account_type=kind, currency_id=currency.id, entity_id=entity.id)
        for kind in (Account.AccountType.BANK, Account.AccountType.OPERATING_REVENUE)
    )
    session.add_all([bank, sales])
    session.flush()
    line = LineItem(
        narration="Sale", account_id=sales.id, amount=Decimal(amount), entity_id=entity.id
    )
    sale = CashSale(
        narration="Sale",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=entity.id,
    )
    session.add_all([line, sale])
    session.flush()
    sale.line_items.add(line)
    sale.post(session)
    return entity.id


def test_a_posted_transaction_is_posted_before_and_after_the_commit(session, entity, currency):
    """Also in a session that does not expire on commit, as the asyncio one."""
    session.expire_on_commit = False
    bank, sales = (
        Account(name=kind.value, account_type=kind, currency_id=currency.id, entity_id=entity.id)
        for kind in (Account.AccountType.BANK, Account.AccountType.OPERATING_REVENUE)
    )
    session.add_all([bank, sales])
    session.flush()
    line = LineItem(
        narration="Sale", account_id=sales.id, amount=Decimal(100), entity_id=entity.id
    )
    sale = CashSale(
        narration="Sale",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=entity.id,
    )
    session.add_all([line, sale])
    session.flush()  # validating the draft loads its Ledgers, of which there are none yet
    sale.line_items.add(line)
    sale.post(session)

    assert sale.is_posted
    session.commit()
    assert sale.is_posted
    sale.narration = "Changed"
    with pytest.raises(PostedTransactionError):
        session.flush()


def test_posting_and_reporting():
    """In two sessions, the second starting with a report."""

    from sqlalchemy.ext.asyncio import (  # pylint: disable=import-outside-toplevel
        create_async_engine,
    )

    async def main():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with get_async_session(engine) as session:
            assert isinstance(session.sync_session, AccountingSession)
            entity_id = await session.run_sync(_record_sale, 100)
            await session.commit()

        def report(session):
            session.entity = session.get(Entity, entity_id)
            return IncomeStatement(session).to_dict()

        async with get_async_session(engine) as session:
            data = await session.run_sync(report)
        await engine.dispose()
        return data

    data = asyncio.run(main())
    assert data["results"]["NET_PROFIT"]["amount"] == "100.0000"
