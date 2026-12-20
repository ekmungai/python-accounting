# tests/test_category_id_keying.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Regression tests for report category keying (L7).

Before this fix section_balances grouped categories by name, so two
different categories with the same name merged into one report line,
and it baked the cashflow display sign into shared account state
(account.movement = movement * -1).
"""
from datetime import datetime

from python_accounting.models import Account, Category
from python_accounting.reports import CashflowStatement
from python_accounting.transactions import CashSale


def test_same_name_categories_stay_separate(
    session, entity, currency, post_document
):
    """L7: two categories with the same name produce two report lines
    with separate totals. Under name keying they merged into one line
    with a combined total of 100."""
    category_one = Category(
        name="Same Name",
        category_account_type=Account.AccountType.OPERATING_REVENUE,
        entity_id=entity.id,
    )
    category_two = Category(
        name="Same Name",
        category_account_type=Account.AccountType.OPERATING_REVENUE,
        entity_id=entity.id,
    )
    session.add_all([category_one, category_two])
    session.flush()
    bank = Account(
        name="Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    revenue_one = Account(
        name="Sales One",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        category_id=category_one.id,
        entity_id=entity.id,
    )
    revenue_two = Account(
        name="Sales Two",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        category_id=category_two.id,
        entity_id=entity.id,
    )
    session.add_all([bank, revenue_one, revenue_two])
    session.flush()
    post_document(CashSale, bank, revenue_one, datetime.now(), "70")
    post_document(CashSale, bank, revenue_two, datetime.now(), "30")

    balances = Account.section_balances(
        session, [Account.AccountType.OPERATING_REVENUE]
    )

    assert len(balances["categories"]) == 2
    assert balances["categories"][category_one.id]["total"] == -70
    assert balances["categories"][category_two.id]["total"] == -30
    assert balances["categories"][category_one.id]["name"] == "Same Name"
    assert balances["categories"][category_two.id]["name"] == "Same Name"
    assert balances["categories"][category_one.id]["accounts"] == [revenue_one]
    assert balances["categories"][category_two.id]["accounts"] == [revenue_two]


def test_cashflow_sign_in_output_not_on_account(
    session, entity, currency, post_document
):
    """L7: the cashflow statement shows revenue as a cash inflow (+100)
    while the revenue account's own movement keeps its true accounting
    sign (-100) after the call. Before this fix the call negated
    account.movement itself, so the object read +100."""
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
    session.add_all([bank, revenue])
    session.flush()
    post_document(CashSale, bank, revenue, datetime.now(), "100")

    statement = CashflowStatement(session)

    assert statement.balances["OPERATING_CASH_FLOW"]["Net Profit"] == 100
    assert statement.totals["OPERATING_CASH_FLOW"] == 100
    assert revenue.movement == -100  # pylint: disable=no-member
