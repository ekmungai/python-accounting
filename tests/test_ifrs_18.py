# tests/test_ifrs_18.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""The statements of IFRS 18: profit or loss by category, and comprehensive income."""

from datetime import datetime
from decimal import Decimal

import pytest

from python_accounting.exceptions import InvalidStatementCategoryError
from python_accounting.models import Account
from python_accounting.reports import (
    BalanceSheet,
    CashflowStatement,
    IncomeStatement,
    StatementOfChangesInEquity,
    StatementOfComprehensiveIncome,
    StatementOfProfitOrLoss,
)
from python_accounting.transactions import CashPurchase, CashSale, JournalEntry
from python_accounting.utils.retranslation import Retranslation
from tests.test_exchange_differences import (  # pylint: disable=unused-import
    fixture_books,
)
from tests.test_exchange_rates import (  # pylint: disable=unused-import
    YEAR,
    _account,
    _document,
    _rate,
    fixture_eur,
)

pytestmark = pytest.mark.usefixtures("late_in_the_year")

KINDS, CATEGORIES = Account.AccountType, Account.StatementCategory
MARCH, JULY = datetime(YEAR, 3, 15), datetime(YEAR, 7, 15)


@pytest.fixture(name="accounts")
def fixture_accounts(session, entity, currency):
    """Accounts of a small trader with a deposit, a loan and income tax."""
    accounts = {}
    for name, kind, category in (
        ("Bank", KINDS.BANK, None),
        ("Loan", KINDS.NON_CURRENT_LIABILITY, None),
        ("Machine", KINDS.NON_CURRENT_ASSET, None),
        ("Capital", KINDS.EQUITY, None),
        ("Tax Payable", KINDS.CURRENT_LIABILITY, None),
        ("Sales", KINDS.OPERATING_REVENUE, None),
        ("Goods", KINDS.OPERATING_EXPENSE, None),
        ("Rent", KINDS.OVERHEAD_EXPENSE, CATEGORIES.OPERATING),
        ("Other Gains", KINDS.NON_OPERATING_REVENUE, None),
        ("Interest Received", KINDS.NON_OPERATING_REVENUE, CATEGORIES.INVESTING),
        ("Loan Interest", KINDS.OTHER_EXPENSE, CATEGORIES.FINANCING),
        ("Income Tax", KINDS.OTHER_EXPENSE, CATEGORIES.INCOME_TAXES),
        ("Closed Shop", KINDS.OTHER_EXPENSE, CATEGORIES.DISCONTINUED_OPERATIONS),
        ("Revaluation Surplus", KINDS.EQUITY, CATEGORIES.OCI_NOT_RECLASSIFIED),
        ("Hedge Reserve", KINDS.EQUITY, CATEGORIES.OCI_RECLASSIFIED),
    ):
        accounts[name] = _account(session, entity, name, kind, currency)
        accounts[name].statement_category = category
    session.commit()
    return accounts


@pytest.fixture(name="year")
def fixture_year(session, accounts):
    """Sales 1000, goods 400, rent 100, interest received 20 and paid 50, tax accrued 90."""

    def post(document, main, line, amount):
        _document(session, document, accounts[main], [(accounts[line], amount)], date=MARCH)

    post(CashSale, "Bank", "Sales", "1000")
    post(JournalEntry, "Interest Received", "Bank", "20")
    post(CashPurchase, "Bank", "Goods", "400")
    post(CashPurchase, "Bank", "Rent", "100")
    post(JournalEntry, "Loan", "Bank", "800")
    post(JournalEntry, "Bank", "Loan Interest", "50")
    post(JournalEntry, "Tax Payable", "Income Tax", "90")
    return post


def _results(statement):
    return dict(statement.result_amounts)


@pytest.mark.usefixtures("year")
def test_the_statement_of_profit_or_loss(session):
    """Each category has its subtotal, and profit is the income statement's."""
    statement = StatementOfProfitOrLoss(session)
    assert _results(statement) == {
        "GROSS_PROFIT": 600,
        "OPERATING_PROFIT": 500,
        "PROFIT_BEFORE_FINANCING_AND_TAXES": 520,
        "PROFIT_BEFORE_TAXES": 470,
        "CONTINUING_PROFIT": 380,
        "PROFIT": 380,
    }
    assert statement.balances["OPERATING"] == {
        "Operating Revenue": -1000,
        "Cost of Sales": 400,
        "Overhead Expense": 100,
    }
    assert statement.balances["FINANCING"] == {"Loan Interest": 50}
    assert IncomeStatement(session).result_amounts["NET_PROFIT"] == 380

    lines = [line.split() for line in str(statement).splitlines()]
    assert ["Cost", "of", "Sales", "-400.0000"] in lines
    assert ["Operating", "Profit", "500.0000"] in lines
    assert not any(line[:1] == ["Discontinued"] for line in lines)

    data = statement.to_dict()
    (interest,) = data["sections"]["INVESTING"]["lines"]
    assert interest["label"] == interest["accounts"][0]["name"] == "Interest Received"
    assert interest["amount"] == "-20.0000"


def test_discontinued_operations(session, year):
    """They come after the profit from continuing operations."""
    year(CashPurchase, "Bank", "Closed Shop", "30")
    statement = StatementOfProfitOrLoss(session)
    results = _results(statement)
    assert (results["CONTINUING_PROFIT"], results["PROFIT"]) == (380, 350)
    assert "Discontinued Operations" in str(statement)


@pytest.mark.usefixtures("year")
def test_the_cash_flow_starts_from_operating_profit(session):
    """Interest received is investing and paid is financing, and income tax is a line."""
    usual, statement = CashflowStatement(session), CashflowStatement(session, ifrs_18=True)
    assert usual.balances["OPERATING_CASH_FLOW"] == {
        "Net Profit": 380,
        "Current Liabilities": 90,
    }
    assert statement.balances["OPERATING_CASH_FLOW"] == {
        "Operating Profit": 500,
        "Current Liabilities": 90,
        "Income Tax Expense": -90,
    }
    assert statement.balances["INVESTMENT_CASH_FLOW"] == {"Interest and Dividends Received": 20}
    assert statement.balances["FINANCING_CASH_FLOW"] == {
        "Non Current Liabilities": 800,
        "Interest Paid": -50,
    }
    assert (
        statement.result_amounts
        == usual.result_amounts
        == {"END_CASH_BALANCE": 1270, "CASHBOOK_BALANCE": 1270}
    )


def test_the_tax_paid_is_the_expense_less_what_is_still_owed(session, year):
    """The line is the expense, and the liability's line what was not paid of it."""
    year(JournalEntry, "Bank", "Tax Payable", "60")
    operating = CashflowStatement(session, ifrs_18=True).balances["OPERATING_CASH_FLOW"]
    assert operating == {
        "Operating Profit": 500,
        "Current Liabilities": 30,
        "Income Tax Expense": -90,
    }


def test_a_long_label_keeps_clear_of_a_large_amount(session, year):
    """Amounts of a hundred million and more leave no room, and still get a space."""
    year(CashSale, "Bank", "Sales", "123456789")
    for statement in (
        StatementOfProfitOrLoss(session),
        StatementOfComprehensiveIncome(session),
        CashflowStatement(session, ifrs_18=True),
        IncomeStatement(session),
    ):
        lines = [line.split() for line in str(statement).splitlines()]
        assert not [line for line in lines if any(
            word[0].isalpha() and word[-1].isdigit() and "." in word for word in line
        )], statement.title
    lines = [line.split() for line in str(StatementOfProfitOrLoss(session)).splitlines()]
    assert ["Profit", "before", "Financing", "and", "Taxes", "123457309.0000"] in lines
    assert ["Operating", "Profit", "123457289.0000"] in lines


def test_interest_added_to_the_loan_is_not_paid(session, year):
    """It is outside operating profit, so there is nothing to add back."""
    year(JournalEntry, "Loan", "Loan Interest", "10")
    statement = CashflowStatement(session, ifrs_18=True)
    assert statement.balances["OPERATING_CASH_FLOW"]["Operating Profit"] == 500
    assert "Non-cash Items" not in statement.balances["OPERATING_CASH_FLOW"]
    assert statement.balances["FINANCING_CASH_FLOW"] == {
        "Non Current Liabilities": 800,
        "Interest Paid": -50,
    }


def test_exchange_differences_on_cash_in_the_investing_category(
    session, entity, currency, eur, books
):
    """Cash is an investing item, so its differences can be too, without any cash flow."""
    entity.currency_id = currency.id
    books["exchange"].statement_category = CATEGORIES.INVESTING
    _rate(session, eur, "1.1", datetime(YEAR, 1, 1), datetime(YEAR, 12, 30))
    _rate(session, eur, "1.2", datetime(YEAR, 12, 31))
    session.commit()
    capital = _account(session, entity, "Capital", KINDS.EQUITY, eur)
    _document(session, JournalEntry, capital, [(books["bank"], "100")], date=MARCH)
    end = datetime(YEAR, 12, 31)
    Retranslation(session, end).post(session)
    session.commit()
    statement = CashflowStatement(session, datetime(YEAR, 1, 1), end, ifrs_18=True)
    assert not statement.balances["OPERATING_CASH_FLOW"]
    assert not statement.balances["INVESTMENT_CASH_FLOW"]
    assert statement.result_amounts["END_CASH_BALANCE"] == 120


def test_comprehensive_income(session, accounts, year):
    """A revaluation is other comprehensive income, and part of equity without more."""
    year(JournalEntry, "Revaluation Surplus", "Machine", "200")
    year(JournalEntry, "Bank", "Hedge Reserve", "15")
    statement = StatementOfComprehensiveIncome(session)
    assert statement.result_amounts == {
        "PROFIT": 380,
        "OTHER_COMPREHENSIVE_INCOME": 185,
        "TOTAL_COMPREHENSIVE_INCOME": 565,
    }
    assert statement.balances["OCI_NOT_RECLASSIFIED"] == {"Revaluation Surplus": -200}
    assert statement.balances["OCI_RECLASSIFIED"] == {"Hedge Reserve": 15}
    assert statement.to_dict()["currency"] == "USD"
    assert "Total Comprehensive Income" in str(statement)

    sheet = BalanceSheet(session).result_amounts
    assert sheet["NET_ASSETS"] == sheet["TOTAL_EQUITY"] == 565
    assert StatementOfChangesInEquity(session).result_amounts["CLOSING_BALANCE"] == 565

    cash = CashflowStatement(session)
    assert not cash.balances["INVESTMENT_CASH_FLOW"]
    assert not cash.non_cash, "a revaluation is not an investing transaction"

    # On disposal the surplus goes to retained earnings, which is not income (IAS 16.41).
    _document(
        session,
        JournalEntry,
        accounts["Capital"],
        [(accounts["Revaluation Surplus"], "200")],
        date=JULY,
    )
    again = StatementOfComprehensiveIncome(session)
    assert again.result_amounts == statement.result_amounts
    later = StatementOfComprehensiveIncome(session, datetime(YEAR, 6, 1))
    assert later.result_amounts["OTHER_COMPREHENSIVE_INCOME"] == 0


@pytest.mark.usefixtures("year")
def test_without_other_comprehensive_income(session):
    """The total is profit."""
    results = StatementOfComprehensiveIncome(session).result_amounts
    assert results["OTHER_COMPREHENSIVE_INCOME"] == 0
    assert results["TOTAL_COMPREHENSIVE_INCOME"] == Decimal(380)


@pytest.mark.parametrize(
    "name, category",
    [
        ("Bank", CATEGORIES.INVESTING),
        ("Capital", CATEGORIES.FINANCING),
        ("Sales", CATEGORIES.OCI_RECLASSIFIED),
        ("Loan", CATEGORIES.OCI_NOT_RECLASSIFIED),
    ],
)
def test_a_category_for_another_type(session, accounts, name, category):
    """Income and expenses have the categories of profit or loss, and Equity those of OCI."""
    accounts[name].statement_category = category
    with pytest.raises(InvalidStatementCategoryError, match="cannot be in the category"):
        session.commit()


@pytest.mark.usefixtures("year")
def test_the_category_can_change_after_posting(session, accounts):
    """It says where the Account is presented, not what was posted."""
    accounts["Rent"].statement_category = CATEGORIES.DISCONTINUED_OPERATIONS
    session.commit()
    results = StatementOfProfitOrLoss(session).result_amounts
    assert (results["OPERATING_PROFIT"], results["PROFIT"]) == (600, 380)
