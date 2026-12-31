# reports/comprehensive_income.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents the statement of comprehensive income of an Entity.

"""
from datetime import datetime

from sqlalchemy import select

from python_accounting.reports.financial_statement import (
    FinancialStatement,
    refuse_mixed_currencies,
)
from python_accounting.models import Account
from python_accounting.reports.income_statement import IncomeStatement
from python_accounting.utils.cash_flows import movements_outside_equity
from python_accounting.utils.dates import get_dates


# pylint: disable=too-few-public-methods
class StatementOfComprehensiveIncome(FinancialStatement):
    """
    Profit or loss and other comprehensive income (IFRS 18.12(b), IAS 1.10(b)).

    Other comprehensive income is the movement of the Equity Accounts whose
    `statement_category` is one of the two OCI categories, such as a revaluation surplus or
    a cash flow hedge reserve. A transfer between Equity Accounts is not income, so moving a
    revaluation surplus to retained earnings is left out.
    """

    is_for_a_period = True

    config = "comprehensive_income"
    """(str): The configuration section for the report."""

    def __init__(
        self, session, start_date: datetime = None, end_date: datetime = None
    ) -> None:
        # Movements alone: the range may span Reporting Periods.
        self.start_date, self.end_date, _, _ = get_dates(
            session, start_date, end_date, single_period=False
        )
        super().__init__(session)
        self._get_sections(self.start_date, self.end_date, False)

        profit = IncomeStatement.profit_balances(session, self.start_date, self.end_date)
        self.currencies |= profit["currencies"]
        refuse_mixed_currencies(self.currencies)

        self.result_amounts[self.results.PROFIT.name] = -profit["closing"]
        self.result_amounts[self.results.OTHER_COMPREHENSIVE_INCOME.name] = -sum(
            self.totals.values()
        )
        self.result_amounts[self.results.TOTAL_COMPREHENSIVE_INCOME.name] = (
            self.result_amounts[self.results.PROFIT.name]
            + self.result_amounts[self.results.OTHER_COMPREHENSIVE_INCOME.name]
        )

        self.printout = (
            self._print_title(),
            self._print_result(self.results.PROFIT),
            self._print_section(self.sections.OCI_NOT_RECLASSIFIED, -1),
            self._print_section(self.sections.OCI_RECLASSIFIED, -1),
            self._print_result(self.results.OTHER_COMPREHENSIVE_INCOME),
            self._print_result(self.results.TOTAL_COMPREHENSIVE_INCOME, True),
        )

    def __repr__(self) -> str:
        return f"""Profit: {self.result_amounts[self.results.PROFIT.name]},
         Total: {self.result_amounts[self.results.TOTAL_COMPREHENSIVE_INCOME.name]}"""

    def _get_sections(
        self,
        start_date: datetime = None,
        end_date: datetime = None,
        full_balance: bool = True,
    ) -> None:
        # Not from the section balances, which leave out an Account whose income of the
        # period was transferred to another.
        amounts = movements_outside_equity(self.session, start_date, end_date)
        for account in self.session.scalars(
            select(Account)
            .where(Account.entity_id == self.session.entity.id)
            .where(Account.account_type == Account.AccountType.EQUITY)
            .where(Account.statement_category.is_not(None))
            .order_by(Account.account_code)
        ):
            if not (amount := amounts.get(account.id)):
                continue
            self.currencies.add(account.balance_currency_code(local=True))
            category = account.category
            self._add(
                account.statement_category.name,
                account.name,
                amount,
                account,
                (
                    (category.id, {"id": category.id, "name": category.name})
                    if category
                    else (0, {"id": 0, "name": account.account_type.value})
                ),
            )
