# tests/test_statement_of_changes_in_equity.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Tests for the Statement of Changes in Equity (M17).

IAS 1.106 and ASC 505-10-50-2 require the movement in equity to be
shown. The figures below are hand-checked: opening balance plus
account movements plus the period's net profit equals the closing
balance, and the closing balance ties to Total Equity on the balance
sheet for the same end date.
"""

from datetime import datetime
from decimal import Decimal

import pytest

from python_accounting.exceptions import MixedCurrencyError

from python_accounting.models import Account, Assignment, Currency, ExchangeRate
from python_accounting.reports import (
    AgingSchedule,
    BalanceSheet,
    StatementOfChangesInEquity,
)
from python_accounting.transactions import (
    CashPurchase,
    CashSale,
    ClientInvoice,
    ClientReceipt,
    JournalEntry,
    SupplierBill,
)
from tests.test_exchange_differences import fixture_books  # noqa: F401  # pylint: disable=unused-import
from tests.test_exchange_rates import _document, fixture_eur  # noqa: F401  # pylint: disable=unused-import


def _account(session, entity, currency, name, account_type):
    account = Account(
        name=name,
        account_type=account_type,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(account)
    session.flush()
    return account


def test_statement_of_changes_in_equity(
    session, entity, currency, post_document
):
    """Capital of 500 and retained earnings of 50 are introduced, then
    the period earns net profit of 100 (sales 200, cost of sales 60,
    overhead 40). Opening 0, movements 550, net profit 100, closing
    650, which is Total Equity on the balance sheet."""
    bank = _account(session, entity, currency, "Bank", Account.AccountType.BANK)
    capital = _account(
        session, entity, currency, "Capital", Account.AccountType.EQUITY
    )
    retained = _account(
        session,
        entity,
        currency,
        "Retained Earnings",
        Account.AccountType.RECONCILIATION,
    )
    revenue = _account(
        session,
        entity,
        currency,
        "Sales",
        Account.AccountType.OPERATING_REVENUE,
    )
    supplier = _account(
        session, entity, currency, "Suppliers", Account.AccountType.PAYABLE
    )
    expense = _account(
        session,
        entity,
        currency,
        "Cost of Sales",
        Account.AccountType.OPERATING_EXPENSE,
    )
    overhead = _account(
        session, entity, currency, "Rent", Account.AccountType.OVERHEAD_EXPENSE
    )

    post_document(JournalEntry, capital, bank, datetime.now(), "500")
    post_document(JournalEntry, retained, bank, datetime.now(), "50")
    post_document(CashSale, bank, revenue, datetime.now(), "200")
    post_document(SupplierBill, supplier, expense, datetime.now(), "60")
    post_document(CashPurchase, bank, overhead, datetime.now(), "40")

    statement = StatementOfChangesInEquity(session)
    rows = {row["account"].name: row for row in statement.rows}
    assert rows["Capital"]["opening"] == 0
    assert rows["Capital"]["movement"] == 500
    assert rows["Capital"]["closing"] == 500
    assert rows["Retained Earnings"]["opening"] == 0
    assert rows["Retained Earnings"]["movement"] == 50
    assert rows["Retained Earnings"]["closing"] == 50

    assert statement.result_amounts["OPENING_BALANCE"] == 0
    assert statement.result_amounts["NET_PROFIT"] == 100
    assert statement.result_amounts["CLOSING_BALANCE"] == 650
    assert (
        statement.result_amounts["CLOSING_BALANCE"]
        == BalanceSheet(session).result_amounts["TOTAL_EQUITY"]
    )

    printout = str(statement)
    assert "Statement of Changes in Equity" in printout
    assert "Net profit for the period" in printout


def test_statement_of_changes_in_equity_opening_balance(
    session, entity, currency, post_document
):
    """Capital of 500 introduced in January is the opening balance of
    a February statement. A further 200 is introduced in February and
    February earns net profit of 140 (sales 200, cost of sales 60),
    so the closing balance is 500 + 200 + 140 = 840."""
    year = datetime.now().year
    bank = _account(session, entity, currency, "Bank", Account.AccountType.BANK)
    capital = _account(
        session, entity, currency, "Capital", Account.AccountType.EQUITY
    )
    revenue = _account(
        session,
        entity,
        currency,
        "Sales",
        Account.AccountType.OPERATING_REVENUE,
    )
    supplier = _account(
        session, entity, currency, "Suppliers", Account.AccountType.PAYABLE
    )
    expense = _account(
        session,
        entity,
        currency,
        "Cost of Sales",
        Account.AccountType.OPERATING_EXPENSE,
    )

    post_document(JournalEntry, capital, bank, datetime(year, 1, 5), "500")
    post_document(JournalEntry, capital, bank, datetime(year, 2, 10), "200")
    post_document(CashSale, bank, revenue, datetime(year, 2, 15), "200")
    post_document(SupplierBill, supplier, expense, datetime(year, 2, 16), "60")

    statement = StatementOfChangesInEquity(
        session, datetime(year, 2, 1), datetime(year, 3, 1)
    )
    (row,) = statement.rows
    assert row["account"].name == "Capital"
    assert row["opening"] == 500
    assert row["movement"] == 200
    assert row["closing"] == 700

    assert statement.result_amounts["OPENING_BALANCE"] == 500
    assert statement.result_amounts["NET_PROFIT"] == 140
    assert statement.result_amounts["CLOSING_BALANCE"] == 840
    assert (
        statement.result_amounts["CLOSING_BALANCE"]
        == BalanceSheet(session, datetime(year, 3, 1)).result_amounts[
            "TOTAL_EQUITY"
        ]
    )


def test_statement_of_changes_in_equity_multi_currency_refusal(
    session, entity, currency, post_document
):
    """Equity in USD and net profit in EUR are refused, not added
    together, when the Entity has no reporting currency. Each part
    passes on its own; the statement adds them, so both currencies
    count, as on the balance sheet."""

    eur = Currency(name="Euros", code="EUR", entity_id=entity.id)
    session.add(eur)
    session.flush()
    bank = _account(session, entity, currency, "Bank", Account.AccountType.BANK)
    capital = _account(
        session, entity, currency, "Capital", Account.AccountType.EQUITY
    )
    eur_bank = _account(session, entity, eur, "EUR Bank", Account.AccountType.BANK)
    eur_revenue = _account(
        session, entity, eur, "EUR Sales", Account.AccountType.OPERATING_REVENUE
    )

    post_document(JournalEntry, capital, bank, datetime.now(), "500")
    post_document(CashSale, eur_bank, eur_revenue, datetime.now(), "100")

    with pytest.raises(MixedCurrencyError) as excinfo:
        StatementOfChangesInEquity(session)
    assert "USD" in str(excinfo.value)
    assert "EUR" in str(excinfo.value)


def test_statement_of_changes_in_equity_reporting_currency(
    session, entity, currency, post_document
):
    """With USD as the reporting currency, EUR capital of 500 at a
    rate of 1.1 moves equity by 550 USD and USD net profit of 100
    closes at 650, tying to Total Equity on the balance sheet."""

    entity.currency_id = currency.id
    entity.multi_currency = True
    session.commit()
    eur = Currency(name="Euros", code="EUR", entity_id=entity.id)
    session.add(eur)
    session.flush()
    session.add(
        ExchangeRate(
            currency_id=eur.id,
            valid_from=datetime(datetime.now().year, 1, 1),
            rate=Decimal("1.1"),
            entity_id=entity.id,
        )
    )
    session.commit()

    bank = _account(session, entity, currency, "Bank", Account.AccountType.BANK)
    revenue = _account(
        session, entity, currency, "Sales", Account.AccountType.OPERATING_REVENUE
    )
    eur_bank = _account(session, entity, eur, "EUR Bank", Account.AccountType.BANK)
    eur_capital = _account(
        session, entity, eur, "EUR Capital", Account.AccountType.EQUITY
    )

    post_document(JournalEntry, eur_capital, eur_bank, datetime.now(), "500")
    post_document(CashSale, bank, revenue, datetime.now(), "100")

    statement = StatementOfChangesInEquity(session)
    (row,) = statement.rows
    assert row["movement"] == Decimal("550.0000")
    assert statement.result_amounts["NET_PROFIT"] == 100
    assert statement.result_amounts["CLOSING_BALANCE"] == Decimal("650.0000")
    assert (
        statement.result_amounts["CLOSING_BALANCE"]
        == BalanceSheet(session).result_amounts["TOTAL_EQUITY"]
    )


def test_statement_of_changes_in_equity_exchange_difference(
    session, entity, currency, books, post_document
):
    """A realised exchange gain (#81) is part of net profit here.

    Capital is 500 USD. A EUR 100 invoice at 1.1 is received at 1.2,
    so revenue is 110 USD and the Assignment posts a 10 USD exchange
    gain. Net profit is 120, closing equity is 620, and it ties to
    Total Equity and to current assets on the balance sheet. The
    receivable is cleared, so the ageing schedule is empty and the
    difference Journal Entry does not appear in it.
    """
    bank = _account(session, entity, currency, "Bank", Account.AccountType.BANK)
    capital = _account(
        session, entity, currency, "Capital", Account.AccountType.EQUITY
    )
    post_document(JournalEntry, capital, bank, datetime.now(), "500")

    invoice = _document(
        session,
        ClientInvoice,
        books["client"],
        [(books["revenue"], "100")],
        exchange_rate=Decimal("1.1"),
    )
    receipt = _document(
        session,
        ClientReceipt,
        books["client"],
        [(books["bank"], "100")],
        exchange_rate=Decimal("1.2"),
    )
    assignment = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt.id,
        assigned_id=invoice.id,
        assigned_type=invoice.__class__.__name__,
        amount=Decimal("100"),
        entity_id=entity.id,
    )
    session.add(assignment)
    session.commit()
    assert assignment.exchange_difference_id is not None

    statement = StatementOfChangesInEquity(session)
    assert statement.result_amounts["NET_PROFIT"] == Decimal("120.0000")
    assert statement.result_amounts["CLOSING_BALANCE"] == Decimal("620.0000")
    balance_sheet = BalanceSheet(session)
    assert (
        statement.result_amounts["CLOSING_BALANCE"]
        == balance_sheet.result_amounts["TOTAL_EQUITY"]
    )
    assert balance_sheet.result_amounts["CURRENT_ASSETS"] == Decimal("620.0000")

    schedule = AgingSchedule(session, Account.AccountType.RECEIVABLE)
    assert not any(schedule.balances.values())


@pytest.mark.usefixtures("late_in_the_year")
def test_statement_of_changes_in_equity_mid_period_start(
    session, entity, currency, post_document
):
    """Capital of 500 on 15 January and a cash sale of 200 on 1
    February, with the statement starting on 1 June. The 200 profit
    earned before the start date is in no equity Account yet, so it
    opens the statement as profit brought forward: opening 700, no
    movement, closing 700, which is Total Equity on the balance sheet.
    Without it the statement closed at 500."""
    year = datetime.now().year
    bank = _account(session, entity, currency, "Bank", Account.AccountType.BANK)
    capital = _account(
        session, entity, currency, "Capital", Account.AccountType.EQUITY
    )
    revenue = _account(
        session,
        entity,
        currency,
        "Sales",
        Account.AccountType.OPERATING_REVENUE,
    )
    post_document(JournalEntry, capital, bank, datetime(year, 1, 15), "500")
    post_document(CashSale, bank, revenue, datetime(year, 2, 1), "200")

    statement = StatementOfChangesInEquity(session, datetime(year, 6, 1))
    assert statement.result_amounts["PROFIT_BROUGHT_FORWARD"] == 200
    assert statement.result_amounts["OPENING_BALANCE"] == 700
    assert statement.result_amounts["NET_PROFIT"] == 0
    assert statement.result_amounts["CLOSING_BALANCE"] == 700
    assert (
        statement.result_amounts["CLOSING_BALANCE"]
        == BalanceSheet(session).result_amounts["TOTAL_EQUITY"]
    )
    assert "Profit brought forward" in str(statement)

    # From the start of the period nothing is brought forward.
    statement = StatementOfChangesInEquity(session)
    assert statement.result_amounts["PROFIT_BROUGHT_FORWARD"] == 0
    assert statement.result_amounts["NET_PROFIT"] == 200
    assert statement.result_amounts["CLOSING_BALANCE"] == 700
    assert "Profit brought forward" not in str(statement)
