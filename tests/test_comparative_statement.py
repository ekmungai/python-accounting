# tests/test_comparative_statement.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""A report next to the same report for earlier periods."""

import json
from datetime import datetime

import pytest

from python_accounting.models import Account, ReportingPeriod
from python_accounting.reports import (
    BalanceSheet,
    CashflowStatement,
    ComparativeStatement,
    IncomeStatement,
    StatementOfChangesInEquity,
    StatementOfProfitOrLoss,
    TrialBalance,
)
from python_accounting.reports.comparative_statement import _year_before
from python_accounting.transactions import CashPurchase, CashSale, JournalEntry
from python_accounting.utils.year_end import YearEnd
from tests.test_exchange_rates import _account, _document
from tests.test_year_end import (  # pylint: disable=unused-import
    LAST_YEAR,
    THIS_YEAR,
    periods,
)

KINDS = Account.AccountType


@pytest.fixture(name="books")
def fixture_books(session, entity, currency, periods):
    """Last year: capital 500, sales 100 to 30 June and 40 after, closed. This year: sales
    300 and rent 50, both in February."""
    names = {
        "Bank": KINDS.BANK,
        "Capital": KINDS.EQUITY,
        "Retained Earnings": KINDS.EQUITY,
        "Sales": KINDS.OPERATING_REVENUE,
        "Rent": KINDS.OVERHEAD_EXPENSE,
    }
    books = {
        name: _account(session, entity, name, kind, currency) for name, kind in names.items()
    }
    session.commit()

    def post(document, main, line, amount, date):
        _document(session, document, books[main], [(books[line], amount)], date=date)

    post(JournalEntry, "Capital", "Bank", "500", datetime(LAST_YEAR, 1, 5))
    post(CashSale, "Bank", "Sales", "100", datetime(LAST_YEAR, 2, 28))
    post(CashSale, "Bank", "Sales", "40", datetime(LAST_YEAR, 9, 1))
    previous, current = periods
    previous.status = ReportingPeriod.Status.ADJUSTING
    session.commit()
    current.status = ReportingPeriod.Status.OPEN
    YearEnd(session, LAST_YEAR, books["Retained Earnings"].id).close(session)
    session.commit()
    post(CashSale, "Bank", "Sales", "300", datetime(THIS_YEAR, 2, 10))
    post(CashPurchase, "Bank", "Rent", "50", datetime(THIS_YEAR, 2, 10))
    return books


def _amounts(statement):
    return {label: amounts for _, label, amounts in statement.layout if amounts}


@pytest.mark.usefixtures("books")
def test_an_income_statement_for_part_of_the_year(session):
    """It is compared with the same months. A line one period lacks is nil there."""
    end = datetime(THIS_YEAR, 6, 30)
    statement = ComparativeStatement(session, IncomeStatement, end_date=end)
    amounts = _amounts(statement)
    assert amounts["Operating Revenue"] == [300, 100]
    assert amounts["Overhead Expense"] == [50, 0]
    assert amounts["Net Profit"] == [250, 100]
    assert [item.start_date.year for item in statement.reports] == [THIS_YEAR, LAST_YEAR]

    text = [line.split() for line in str(statement).splitlines()]
    assert ["From", f"{THIS_YEAR}-01-01", f"{LAST_YEAR}-01-01"] in text
    assert ["To", f"{THIS_YEAR}-06-30", f"{LAST_YEAR}-06-30"] in text
    assert ["Net", "Profit", "250.0000", "100.0000"] in text

    data = json.loads(statement.to_json())
    line = next(line for line in data["lines"] if line["label"] == "Overhead Expense")
    assert line == {
        "kind": "line",
        "label": "Overhead Expense",
        "amounts": ["50.0000", "0.0000"],
    }
    assert data["periods"][1]["results"]["NET_PROFIT"]["amount"] == "100.0000"


@pytest.mark.usefixtures("books")
def test_the_end_of_february(session):
    """The last day of a month is compared with the last day of that month."""
    end = datetime(THIS_YEAR, 3, 1)
    end = end.replace(month=2, day=29 if THIS_YEAR % 4 == 0 else 28)
    statement = ComparativeStatement(session, IncomeStatement, end_date=end)
    last = statement.reports[1].end_date
    assert (last.month, last.day) == (2, 29 if LAST_YEAR % 4 == 0 else 28)
    assert _amounts(statement)["Net Profit"] == [250, 100]


@pytest.mark.parametrize(
    "date, earlier",
    [
        ((2025, 2, 28), (2024, 2, 29)),
        ((2024, 2, 29), (2023, 2, 28)),
        ((2025, 2, 27), (2024, 2, 27)),
        ((2025, 6, 30), (2024, 6, 30)),
    ],
)
def test_the_end_of_february_around_a_leap_year(date, earlier):
    """In whatever year the tests run: the last day of February is compared with the last."""
    assert _year_before(datetime(*date, 23, 59)) == datetime(*earlier, 23, 59)


@pytest.mark.usefixtures("books")
@pytest.mark.parametrize("report", [BalanceSheet, TrialBalance])
def test_a_balance_sheet_is_compared_with_the_last_year_end(session, report):
    """Not with the same date a year earlier."""
    end = datetime(THIS_YEAR, 6, 30)
    statement = ComparativeStatement(session, report, end_date=end)
    last = statement.reports[1].end_date
    assert (last.year, last.month, last.day) == (LAST_YEAR, 12, 31)
    assert _amounts(statement)["Bank"] == [890, 640]
    assert ["As", "at", f"{THIS_YEAR}-06-30", f"{LAST_YEAR}-12-31"] in [
        line.split() for line in str(statement).splitlines()
    ]


@pytest.mark.usefixtures("books")
def test_no_column_before_the_first_period(session):
    """The first statements have nothing to compare with."""
    statement = ComparativeStatement(session, BalanceSheet, comparatives=5)
    assert len(statement.reports) == 2
    first = ComparativeStatement(
        session, IncomeStatement, end_date=datetime(LAST_YEAR, 12, 31)
    )
    assert _amounts(first)["Net Profit"] == [140]


@pytest.mark.usefixtures("books")
def test_the_options_of_the_report(session):
    """They are passed on for every period."""
    end = datetime(THIS_YEAR, 12, 31)
    statement = ComparativeStatement(session, CashflowStatement, end_date=end, ifrs_18=True)
    amounts = _amounts(statement)
    assert amounts["Operating Profit"] == [250, 140]
    assert amounts["Equity"] == [0, 500]
    assert amounts["Cashbook Balance"] == [890, 640]
    labels = [label for _, label, _ in statement.layout]
    assert labels.index("Financing Cash Flow") + 1 == labels.index("Equity")


def test_an_account_moved_to_another_category(session, books):
    """It moves in every period, so they stay comparable (IFRS 18.33)."""
    end = datetime(THIS_YEAR, 12, 31)
    books["Sales"].statement_category = Account.StatementCategory.INVESTING
    session.commit()
    amounts = _amounts(ComparativeStatement(session, StatementOfProfitOrLoss, end_date=end))
    assert amounts["Sales"] == [300, 140]
    assert amounts["Operating Profit"] == [-50, 0]


@pytest.mark.usefixtures("books")
def test_the_statement_of_changes_in_equity(session):
    """It has columns of its own, so the periods come one after the other."""
    end = datetime(THIS_YEAR, 12, 31)
    statement = ComparativeStatement(session, StatementOfChangesInEquity, end_date=end)
    assert str(statement).count("Statement of Changes in Equity") == 2
    assert [
        item["results"]["CLOSING_BALANCE"]["amount"]
        for item in statement.to_dict()["periods"]
    ] == ["890.0000", "640.0000"]
    assert repr(statement) == (
        f"Statement of Changes in Equity: {THIS_YEAR}-12-31, {LAST_YEAR}-12-31"
    )
