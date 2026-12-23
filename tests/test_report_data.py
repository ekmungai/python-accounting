# tests/test_report_data.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Reports as data, their number of queries, and Account types they do not show."""

import json
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import event

from python_accounting.config import config
from python_accounting.exceptions import UnreportedAccountTypeError
from python_accounting.models import Account, Category
from python_accounting.reports import (
    AgingSchedule,
    BalanceSheet,
    CashflowStatement,
    IncomeStatement,
    StatementOfChangesInEquity,
    TrialBalance,
)
from python_accounting.transactions import CashSale, ClientInvoice, JournalEntry


@pytest.fixture
def books(session, entity, currency, post_document):
    """Capital of 500, a cash sale of 100.5 and an unpaid one of 30."""
    currency.decimal_places = 2
    kinds = Account.AccountType
    category = Category(
        name="Main", category_account_type=kinds.BANK, entity_id=entity.id
    )
    session.add(category)
    session.flush()
    accounts = {
        name: Account(
            name=name,
            account_type=kind,
            category_id=category.id if kind == kinds.BANK else None,
            currency_id=currency.id,
            entity_id=entity.id,
        )
        for name, kind in {
            "bank": kinds.BANK,
            "client": kinds.RECEIVABLE,
            "capital": kinds.EQUITY,
            "sales": kinds.OPERATING_REVENUE,
        }.items()
    }
    session.add_all(accounts.values())
    session.commit()
    date = datetime.now()
    post_document(JournalEntry, accounts["capital"], accounts["bank"], date, "500")
    post_document(CashSale, accounts["bank"], accounts["sales"], date, "100.5")
    post_document(ClientInvoice, accounts["client"], accounts["sales"], date, "30")
    return accounts


def test_the_balance_sheet_as_data(session, entity, books):
    """Everything the printed report has, and the Accounts behind each line."""
    data = json.loads(BalanceSheet(session).to_json())
    assert data["report"] == "balance_sheet"
    assert data["entity"] == {"id": entity.id, "name": "Test Entity"}
    assert data["currency"] == "USD"
    assert data["end_date"] == datetime.now().date().isoformat()
    assert "start_date" not in data
    assets = data["sections"]["ASSETS"]
    assert assets["total"] == "630.50"
    assert assets["lines"][0] == {
        "label": "Bank",
        "amount": "600.50",
        "accounts": [
            {
                "id": books["bank"].id,
                "code": books["bank"].account_code,
                "name": "Bank",
                "category": "Main",
                "amount": "600.50",
            }
        ],
    }
    assert data["sections"]["EQUITY"]["total"] == "-500.00"
    assert data["results"]["TOTAL_EQUITY"] == {
        "label": "Total Equity",
        "amount": "630.50",
    }


def test_reports_on_a_period_as_data(session, books):
    """They have a start date, and keep their amounts whatever is reported next."""
    assert books
    income, cash = IncomeStatement(session), CashflowStatement(session)
    equity = StatementOfChangesInEquity(session)
    TrialBalance(session, datetime.now())
    for report in (income, cash, equity):
        assert report.to_dict()["start_date"] == f"{datetime.now().year}-01-01"
    assert income.to_dict()["results"]["NET_PROFIT"]["amount"] == "130.50"
    line = income.to_dict()["sections"]["OPERATING_REVENUES"]["lines"][0]
    assert line["accounts"][0]["amount"] == "-130.50"
    assert cash.to_dict()["results"]["END_CASH_BALANCE"]["amount"] == "600.50"
    assert [
        (row["name"], row["opening"], row["movement"], row["closing"])
        for row in equity.to_dict()["rows"]
    ] == [("Capital", "0.00", "500.00", "500.00")]


def test_the_aging_schedule_as_data(session, books):
    """Totals by bracket, and the same for each Account."""
    schedule = AgingSchedule(session, Account.AccountType.RECEIVABLE)
    data = json.loads(schedule.to_json(indent=2))
    assert data["account_type"] == "Receivable"
    assert data["balances"]["current"] == "30.00"
    (account,) = data["accounts"]
    assert account["id"] == books["client"].id
    assert account["balances"]["current"] == "30.00"


def test_an_empty_report_as_data(session, entity):
    """There is no currency to name, and the amounts are zero."""
    assert entity
    data = TrialBalance(session).to_dict()
    assert data["currency"] is None
    assert data["results"]["DEBIT"]["amount"] == "0.0000"


def test_queries_do_not_grow_with_the_accounts(session, entity, currency, books):
    """A trial balance used to take six queries for each Account."""
    counts = []

    def count(*_):
        counts[-1] += 1

    def queries(report) -> int:
        session.expire_all()
        counts.append(0)
        report(session)
        return counts[-1]

    event.listen(session.get_bind(), "before_cursor_execute", count)
    reports = (TrialBalance, BalanceSheet, IncomeStatement, CashflowStatement)
    before = [queries(report) for report in reports]
    counts.append(0)
    session.add_all(
        Account(
            name=f"Account {number}",
            account_type=books["bank"].account_type,
            currency_id=currency.id,
            entity_id=entity.id,
        )
        for number in range(40)
    )
    session.commit()
    assert [queries(report) for report in reports] == before
    assert max(before) < 100


@pytest.mark.parametrize("days", [400, 1, 0])
def test_section_balances_agree_with_the_accounts(session, books, days):
    """Read together or one by one, for a start before, in or at the start of the year."""
    end = datetime.now()
    start = end - timedelta(days=days) if days else datetime(end.year, 1, 1)
    for account in books.values():
        section = Account.section_balances(session, [account.account_type], start, end)
        movement = account.balance_movement(session, start, end)
        assert section["movement"] == movement
        assert section["closing"] - section["opening"] == movement
    section = Account.section_balances(
        session, [books["bank"].account_type], end + timedelta(seconds=1), end
    )
    assert section["opening"] == Decimal("600.5")


@pytest.mark.parametrize("report", [TrialBalance, BalanceSheet])
def test_an_account_type_in_no_section(monkeypatch, session, books, report):
    """The report is refused rather than left without the type's amounts."""
    assert books
    for name in ("trial_balance", "balance_sheet", "income_statement"):
        for section in config.reports[name]["sections"].values():
            monkeypatch.setitem(
                section,
                "account_types",
                [kind for kind in section["account_types"] if kind != "RECEIVABLE"],
            )
    with pytest.raises(UnreportedAccountTypeError) as error:
        report(session)
    assert "RECEIVABLE Accounts have a balance" in str(error.value)
