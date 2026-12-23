# tests/test_new_year.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""The first record of a new year opens the year's Reporting Period, whatever it is."""

from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from python_accounting.database.session import get_session
from python_accounting.exceptions import AdjustingReportingPeriodError
from python_accounting.models import (
    Account,
    Balance,
    Entity,
    LineItem,
    ReportingPeriod,
    Transaction,
)
from python_accounting.transactions import CashSale

YEAR = datetime.today().year


@pytest.fixture
def accounts(session, entity, currency):
    """A bank and a revenue account."""
    accounts = [
        Account(name=name, account_type=kind, currency_id=currency.id, entity_id=entity.id)
        for name, kind in (
            ("Bank", Account.AccountType.BANK),
            ("Revenue", Account.AccountType.OPERATING_REVENUE),
        )
    ]
    session.add_all(accounts)
    session.commit()
    return accounts


def _sale(bank, date):
    return CashSale(
        narration="First sale",
        transaction_date=date,
        account_id=bank.id,
        entity_id=bank.entity_id,
    )


def _statuses(session, entity_id) -> dict:
    return {
        period.calendar_year: period.status
        for period in session.scalars(
            select(ReportingPeriod).where(ReportingPeriod.entity_id == entity_id)
        )
    }


ROLLED = {
    YEAR: ReportingPeriod.Status.ADJUSTING,
    YEAR + 1: ReportingPeriod.Status.OPEN,
}


@pytest.mark.parametrize("load_period", [True, False])
def test_first_sale_of_the_year(session, entity, accounts, freeze_today, load_period):
    """A Transaction can be the first record of the year, and posts to the new period."""
    bank, revenue = accounts
    if load_period:
        assert entity.reporting_period.calendar_year == YEAR
    freeze_today(YEAR + 1, 1, 5)

    sale = _sale(bank, datetime(YEAR + 1, 1, 5))
    session.add(sale)
    session.flush()
    line = LineItem(
        narration="Sale", account_id=revenue.id, amount=100, entity_id=entity.id
    )
    session.add(line)
    sale.line_items.add(line)
    sale.post(session)
    session.commit()

    assert _statuses(session, entity.id) == ROLLED
    assert entity.reporting_period.calendar_year == YEAR + 1
    assert sale.transaction_no == "CS02/0001"
    assert bank.closing_balance(session, datetime(YEAR + 1, 1, 6)) == Decimal(100)


def test_first_sale_of_the_year_in_a_new_session(engine, session, accounts, freeze_today):
    """The Transaction may also be the first record of its session."""
    bank, _ = accounts
    entity_id, sale = bank.entity_id, _sale(bank, datetime(YEAR + 1, 1, 5))
    session.close()
    freeze_today(YEAR + 1, 1, 5)

    with get_session(engine) as new_session:
        new_session.add(sale)
        new_session.commit()
        assert sale.transaction_no == "CS02/0001"
        assert _statuses(new_session, entity_id) == ROLLED


def test_first_sales_of_the_year_added_together(session, entity, accounts, freeze_today):
    """Transactions added at once are numbered in order."""
    bank, _ = accounts
    freeze_today(YEAR + 1, 1, 5)
    sales = [_sale(bank, datetime(YEAR + 1, 1, 5)) for _ in range(3)]
    session.add_all(sales)
    session.commit()

    assert [sale.transaction_no for sale in sales] == [
        "CS02/0001",
        "CS02/0002",
        "CS02/0003",
    ]
    assert _statuses(session, entity.id) == ROLLED


def test_first_line_item_of_the_year_brings_its_transaction(
    session, entity, accounts, freeze_today
):
    """A Line Item added with its Transaction stays linked to it."""
    bank, revenue = accounts
    freeze_today(YEAR + 1, 1, 5)
    sale = _sale(bank, datetime(YEAR + 1, 1, 5))
    line = LineItem(
        narration="Sale",
        account_id=revenue.id,
        amount=10,
        entity_id=entity.id,
        transaction=sale,
    )
    session.add(line)
    session.commit()

    assert sale.transaction_no == "CS02/0001"
    assert line.transaction_id == sale.id


def test_first_opening_balance_of_the_year(session, entity, accounts, freeze_today):
    """An opening Balance added first belongs to the new period, not the previous one."""
    bank, _ = accounts
    freeze_today(YEAR + 1, 1, 5)
    balance = Balance(
        transaction_date=datetime(YEAR, 12, 1),
        transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
        amount=50,
        balance_type=Balance.BalanceType.DEBIT,
        account_id=bank.id,
        entity_id=entity.id,
    )
    session.add(balance)
    session.commit()

    assert balance.reporting_period.calendar_year == YEAR + 1


def test_first_sale_of_the_year_without_autoflush(
    session, entity, accounts, freeze_today
):
    """The period opens once when the caller has turned autoflush off."""
    bank, _ = accounts
    freeze_today(YEAR + 1, 1, 5)
    with session.no_autoflush:
        session.add(_sale(bank, datetime(YEAR + 1, 1, 5)))
    session.commit()

    assert _statuses(session, entity.id) == ROLLED


def test_a_late_sale_of_last_year_is_still_refused_after_the_year_changes(
    session, entity, accounts, freeze_today
):
    """The year changes even if the first record is then refused, and can be rolled back."""

    bank, _ = accounts
    freeze_today(YEAR + 1, 1, 5)
    session.add(_sale(bank, datetime(YEAR, 12, 30)))
    with pytest.raises(AdjustingReportingPeriodError):
        session.commit()
    session.rollback()

    assert _statuses(session, entity.id) == {YEAR: ReportingPeriod.Status.OPEN}


def test_deleting_a_record_first_in_the_new_year(
    session, entity, accounts, freeze_today
):
    """The history of a deletion opens the period without losing the deletion."""
    bank, _ = accounts
    freeze_today(YEAR + 1, 1, 5)
    session.delete(bank)
    session.commit()

    assert session.get(Account, bank.id) is None
    assert session.get(Account, bank.id, include_deleted=True) is not None
    assert _statuses(session, entity.id) == ROLLED


def test_new_entity_still_gets_its_period(engine):
    """A new Entity opens its first period on being added."""
    with get_session(engine) as session:
        session.add(Entity(name="New"))
        assert session.entity.reporting_period.calendar_year == YEAR
