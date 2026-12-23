# tests/test_presentation_mapping.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Tests for the presentation mapping (M17).

The mapping itself lives in `docs/presentation_mapping.md`: the
library produces the primary financial statements in a presentation
consistent with US GAAP (ASC 205, 210, 220, 230, 505) and IFRS
(IAS 1, IAS 7), with the gaps and the parts left to the preparer
listed there. These tests assert the mapped rules that are testable
in code: no offsetting, cashflow classification into
operating/investing/financing, cashflow reconciliation (opening cash
plus net cash flow equals closing cash), the current and non-current
balance sheet subtotals, and the default income statement labels.
"""

from datetime import datetime

from python_accounting.models import Account
from python_accounting.reports import (
    BalanceSheet,
    CashflowStatement,
    IncomeStatement,
)
from python_accounting.transactions import (
    CashPurchase,
    CashSale,
    ClientInvoice,
    JournalEntry,
    SupplierBill,
)


def test_no_offsetting_in_reports(session, entity, currency, post_document):
    """M17 (IAS 1, no offsetting): a 100 receivable and a 100 payable
    stay separate lines. The balance sheet shows assets of 100 and
    liabilities of -100 rather than netting them to zero, and the
    income statement shows revenue of -100 and expense of 100 rather
    than netting them to zero; net profit is 0 either way, so only
    the separate lines prove the rule."""
    client = Account(
        name="Client",
        account_type=Account.AccountType.RECEIVABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    supplier = Account(
        name="Supplier",
        account_type=Account.AccountType.PAYABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    revenue = Account(
        name="Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    expense = Account(
        name="Cost of Sales",
        account_type=Account.AccountType.OPERATING_EXPENSE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([client, supplier, revenue, expense])
    session.flush()
    post_document(ClientInvoice, client, revenue, datetime.now(), "100")
    post_document(SupplierBill, supplier, expense, datetime.now(), "100")

    balance_sheet = BalanceSheet(session)
    assert balance_sheet.balances["ASSETS"]["Receivable"] == 100
    assert balance_sheet.balances["LIABILITIES"]["Payable"] == -100
    assert balance_sheet.totals["ASSETS"] == 100
    assert balance_sheet.totals["LIABILITIES"] == -100

    income_statement = IncomeStatement(session)
    assert income_statement.totals["OPERATING_REVENUES"] == -100
    assert income_statement.totals["OPERATING_EXPENSES"] == 100
    assert income_statement.result_amounts["NET_PROFIT"] == 0


def test_cashflow_classification(session, entity, currency, post_document):
    """M17 (IAS 7): cash flows land in the right classification. A 200
    cash sale is operating (net profit 200, no receivables, payables,
    or tax movements); a 100 cash purchase of a non-current asset is
    investing (-100); a 50 journal entry crediting equity is financing
    (+50). The net cash flow is 200 - 100 + 50 = 150."""
    bank = Account(
        name="Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    revenue = Account(
        name="Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    asset = Account(
        name="Plant",
        account_type=Account.AccountType.NON_CURRENT_ASSET,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    equity = Account(
        name="Capital",
        account_type=Account.AccountType.EQUITY,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([bank, revenue, asset, equity])
    session.flush()
    post_document(CashSale, bank, revenue, datetime.now(), "200")
    post_document(CashPurchase, bank, asset, datetime.now(), "100")
    post_document(JournalEntry, equity, bank, datetime.now(), "50")

    statement = CashflowStatement(session)

    assert statement.totals["OPERATING_CASH_FLOW"] == 200
    assert statement.balances["OPERATING_CASH_FLOW"]["Net Profit"] == 200
    assert statement.totals["INVESTMENT_CASH_FLOW"] == -100
    assert statement.balances["INVESTMENT_CASH_FLOW"]["Non Current Assets"] == -100
    assert statement.totals["FINANCING_CASH_FLOW"] == 50
    assert statement.balances["FINANCING_CASH_FLOW"]["Equity"] == 50
    assert statement.totals["NET_CASH_FLOW"] == 150


def test_cashflow_reconciliation(session, entity, currency, post_document):
    """M17 (IAS 7): the statement reconciles. With no opening cash,
    beginning cash (0) plus net cash flow (150) equals the ending cash
    balance (150), and the ending balance agrees with the cashbook
    balance (the bank account's closing balance of 150)."""
    bank = Account(
        name="Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    revenue = Account(
        name="Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    asset = Account(
        name="Plant",
        account_type=Account.AccountType.NON_CURRENT_ASSET,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    equity = Account(
        name="Capital",
        account_type=Account.AccountType.EQUITY,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([bank, revenue, asset, equity])
    session.flush()
    post_document(CashSale, bank, revenue, datetime.now(), "200")
    post_document(CashPurchase, bank, asset, datetime.now(), "100")
    post_document(JournalEntry, equity, bank, datetime.now(), "50")

    statement = CashflowStatement(session)

    beginning = statement.balances["NET_CASH_FLOW"]["Beginning Cash Balance"]
    net = statement.balances["NET_CASH_FLOW"]["Net Cash Flow"]
    assert beginning == 0
    assert net == 150
    assert beginning + net == statement.result_amounts["END_CASH_BALANCE"]
    assert statement.result_amounts["END_CASH_BALANCE"] == 150
    assert (
        statement.result_amounts["CASHBOOK_BALANCE"]
        == statement.result_amounts["END_CASH_BALANCE"]
    )


def test_current_and_non_current_subtotals(
    session, entity, currency, post_document
):
    """M17 (IAS 1.60; ASC 210): the balance sheet prints current and
    non-current subtotals. Hand-checked: bank 470 (500 capital + 80
    loan + 30 current liability - 100 plant - 40 inventory), plant
    100, receivable 70, inventory 40, so current assets are 580 and
    non-current assets 100. The loan of 80 is the non-current
    liability; the current liability of 30 and payable of 60 make
    current liabilities of 90. Net assets and total equity are both
    680 - 170 = 510 (capital 500 plus net profit 10)."""
    accounts = {}
    for name, account_type in (
        ("Bank", Account.AccountType.BANK),
        ("Capital", Account.AccountType.EQUITY),
        ("Loan", Account.AccountType.NON_CURRENT_LIABILITY),
        ("Accruals", Account.AccountType.CURRENT_LIABILITY),
        ("Plant", Account.AccountType.NON_CURRENT_ASSET),
        ("Inventory", Account.AccountType.INVENTORY),
        ("Client", Account.AccountType.RECEIVABLE),
        ("Sales", Account.AccountType.OPERATING_REVENUE),
        ("Supplier", Account.AccountType.PAYABLE),
        ("Costs", Account.AccountType.OPERATING_EXPENSE),
    ):
        accounts[name] = Account(
            name=name,
            account_type=account_type,
            currency_id=currency.id,
            entity_id=entity.id,
        )
    session.add_all(accounts.values())
    session.flush()

    post_document(
        JournalEntry, accounts["Capital"], accounts["Bank"], datetime.now(), "500"
    )
    post_document(
        JournalEntry, accounts["Loan"], accounts["Bank"], datetime.now(), "80"
    )
    post_document(
        JournalEntry, accounts["Accruals"], accounts["Bank"], datetime.now(), "30"
    )
    post_document(
        CashPurchase, accounts["Bank"], accounts["Plant"], datetime.now(), "100"
    )
    post_document(
        JournalEntry, accounts["Bank"], accounts["Inventory"], datetime.now(), "40"
    )
    post_document(
        ClientInvoice, accounts["Client"], accounts["Sales"], datetime.now(), "70"
    )
    post_document(
        SupplierBill, accounts["Supplier"], accounts["Costs"], datetime.now(), "60"
    )

    balance_sheet = BalanceSheet(session)
    assert balance_sheet.result_amounts["CURRENT_ASSETS"] == 580
    assert balance_sheet.result_amounts["NON_CURRENT_ASSETS"] == 100
    assert balance_sheet.result_amounts["CURRENT_LIABILITIES"] == -90
    assert balance_sheet.result_amounts["NON_CURRENT_LIABILITIES"] == -80
    assert balance_sheet.totals["ASSETS"] == 680
    assert balance_sheet.totals["LIABILITIES"] == -170
    assert balance_sheet.result_amounts["NET_ASSETS"] == 510
    assert balance_sheet.result_amounts["TOTAL_EQUITY"] == 510

    printout = str(balance_sheet)
    for label in (
        "Total Current Assets",
        "Total Non-Current Assets",
        "Total Current Liabilities",
        "Total Non-Current Liabilities",
    ):
        assert label in printout


def test_income_statement_default_labels(
    session, entity, currency, post_document
):
    """M17: the default income statement labels say what each section
    holds. OPERATING_EXPENSE is cost of sales, DIRECT_EXPENSE,
    OVERHEAD_EXPENSE and OTHER_EXPENSE are operating expenses, and
    the subtotal after other income is gross profit plus other
    income. No section is labelled non-operating. Figures: sales
    200, cost of sales 60, gross profit 140, other income 30, gross
    profit plus other income 170, operating expenses 40, net profit
    130."""
    accounts = {}
    for name, account_type in (
        ("Bank", Account.AccountType.BANK),
        ("Sales", Account.AccountType.OPERATING_REVENUE),
        ("Supplier", Account.AccountType.PAYABLE),
        ("Costs", Account.AccountType.OPERATING_EXPENSE),
        ("Interest", Account.AccountType.NON_OPERATING_REVENUE),
        ("Rent", Account.AccountType.OVERHEAD_EXPENSE),
    ):
        accounts[name] = Account(
            name=name,
            account_type=account_type,
            currency_id=currency.id,
            entity_id=entity.id,
        )
    session.add_all(accounts.values())
    session.flush()

    post_document(
        CashSale, accounts["Bank"], accounts["Sales"], datetime.now(), "200"
    )
    post_document(
        SupplierBill, accounts["Supplier"], accounts["Costs"], datetime.now(), "60"
    )
    post_document(
        JournalEntry, accounts["Interest"], accounts["Bank"], datetime.now(), "30"
    )
    post_document(
        CashPurchase, accounts["Bank"], accounts["Rent"], datetime.now(), "40"
    )

    statement = IncomeStatement(session)
    assert statement.result_amounts["GROSS_PROFIT"] == 140
    assert statement.result_amounts["TOTAL_REVENUE"] == 170
    assert statement.result_amounts["TOTAL_EXPENSES"] == 40
    assert statement.result_amounts["NET_PROFIT"] == 130

    printout = str(statement)
    assert "Cost of Sales" in printout
    assert "Other Income" in printout
    assert "Gross Profit plus Other Income" in printout
    assert "Operating Expenses" in printout
    assert "Non Operating" not in printout
    assert "Total Revenue" not in printout
