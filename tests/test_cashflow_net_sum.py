# tests/test_cashflow_net_sum.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Regression tests for the cashflow net total (L9).

Before this fix the net cash flow was sum(self.totals.values()), which
included self.totals["NET_CASH_FLOW"] itself. That was correct only
because the entry was still 0 at that point; populating it earlier
would double count it.
"""
from datetime import datetime

from python_accounting.models import Account
from python_accounting.reports import CashflowStatement
from python_accounting.transactions import CashPurchase, CashSale


def _setup(session, entity, currency, post_document):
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
        name="Equipment",
        account_type=Account.AccountType.NON_CURRENT_ASSET,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([bank, revenue, asset])
    session.flush()
    post_document(CashSale, bank, revenue, datetime.now(), "100")
    post_document(CashPurchase, bank, asset, datetime.now(), "40")


def _section_sum(statement):
    return (
        statement.totals["OPERATING_CASH_FLOW"]
        + statement.totals["INVESTMENT_CASH_FLOW"]
        + statement.totals["FINANCING_CASH_FLOW"]
    )


def test_net_cash_flow_is_the_sum_of_the_section_totals(
    session, entity, currency, post_document
):
    """L9: the net cash flow equals the sum of the operating, investing
    and financing section totals."""
    _setup(session, entity, currency, post_document)
    statement = CashflowStatement(session)

    assert statement.totals["NET_CASH_FLOW"] == _section_sum(statement)
    assert (
        statement.balances["NET_CASH_FLOW"]["Net Cash Flow"]
        == statement.totals["NET_CASH_FLOW"]
    )


def test_net_cash_flow_ignores_a_prepopulated_net_key(
    session, entity, currency, post_document
):
    """L9: the double-count case -- with the net key already populated
    before the sum runs, the net cash flow is still just the section
    totals. Under the old sum over totals.values() it would have
    included the pre-populated 500."""

    class PrePopulatedCashflow(CashflowStatement):  # pylint: disable=too-few-public-methods
        def _get_sections(self, *args, **kwargs):
            super()._get_sections(*args, **kwargs)
            self.totals["NET_CASH_FLOW"] = 500

    _setup(session, entity, currency, post_document)
    statement = PrePopulatedCashflow(session)

    assert statement.totals["NET_CASH_FLOW"] == _section_sum(statement)
