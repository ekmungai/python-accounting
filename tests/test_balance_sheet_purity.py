# tests/test_balance_sheet_purity.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Regression tests for balance sheet purity (L8).

Before this fix the balance sheet added net profit into the shared
balances["credit"] bucket after _get_sections, so the bucket no longer
matched the printed sections, and IncomeStatement.net_profit used
full_balance=True while the income statement itself used
full_balance=False.
"""
from datetime import datetime

from python_accounting.models import Account
from python_accounting.reports import BalanceSheet, IncomeStatement
from python_accounting.transactions import CashPurchase, CashSale, SupplierBill


def test_balance_sheet_buckets_match_printed_sections(
    session, entity, currency, post_document
):
    """L8: balances["credit"] is the sum of the printed credit sections.

    Bank closes at 60 (debit) and the payable at -25 (credit). The old
    code reported balances["credit"] == -60, having added the net profit
    of 35 into the bucket after the sections were printed.
    """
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
    expense = Account(
        name="Expenses",
        account_type=Account.AccountType.OPERATING_EXPENSE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    payable = Account(
        name="Supplier",
        account_type=Account.AccountType.PAYABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([bank, revenue, expense, payable])
    session.flush()
    post_document(CashSale, bank, revenue, datetime.now(), "100")
    post_document(CashPurchase, bank, expense, datetime.now(), "40")
    post_document(SupplierBill, payable, expense, datetime.now(), "25")

    statement = BalanceSheet(session)

    assert statement.balances["debit"] == 60
    assert statement.balances["credit"] == -25
    assert statement.balances["ASSETS"]["Bank"] == 60
    assert statement.balances["LIABILITIES"]["Payable"] == -25
    assert statement.balances["credit"] == sum(
        balance
        for section in ("ASSETS", "LIABILITIES", "EQUITY")
        for balance in statement.balances[section].values()
        if balance < 0
    )


def test_net_profit_agrees_between_statements(
    session, entity, currency, post_document
):
    """L8: the income statement and the balance sheet agree on net profit.

    Revenue 100 less expenses 65 gives a net profit of 35; with no equity
    accounts the balance sheet's total equity is the same 35. The
    full_balance change itself is value-neutral today because
    Balance.validate rejects opening balances on income statement
    accounts, so this pins the agreement, not a new value.
    """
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
    expense = Account(
        name="Expenses",
        account_type=Account.AccountType.OPERATING_EXPENSE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    payable = Account(
        name="Supplier",
        account_type=Account.AccountType.PAYABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([bank, revenue, expense, payable])
    session.flush()
    post_document(CashSale, bank, revenue, datetime.now(), "100")
    post_document(CashPurchase, bank, expense, datetime.now(), "40")
    post_document(SupplierBill, payable, expense, datetime.now(), "25")

    income = IncomeStatement(session)
    balance = BalanceSheet(session)

    assert income.result_amounts["NET_PROFIT"] == 35
    assert balance.result_amounts["TOTAL_EQUITY"] == 35
    assert (
        IncomeStatement.net_profit(session)
        == income.result_amounts["NET_PROFIT"]
    )
