# reports/profit_or_loss.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents the statement of profit or loss of IFRS 18.

"""
from datetime import datetime

from python_accounting.models import Account
from python_accounting.reports.financial_statement import (
    FinancialStatement,
    refuse_mixed_currencies,
)
from python_accounting.reports.income_statement import IncomeStatement
from python_accounting.utils.dates import get_dates


# pylint: disable=too-few-public-methods
class StatementOfProfitOrLoss(FinancialStatement):
    """
    The statement of profit or loss as IFRS 18 requires it for years starting on or after
    1 January 2027: income and expenses in the operating, investing, financing, income taxes
    and discontinued operations categories, with operating profit and profit before financing
    and income taxes as subtotals.

    The category of an Account is its `statement_category`, operating if it has none. The
    operating category is presented by function, as in the `IncomeStatement`. The others list
    their Accounts by name.
    """

    is_for_a_period = True

    config = "profit_or_loss"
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

        def subtotal(result, before, section):
            self.result_amounts[result.name] = before - self.totals[section.name]
            return self.result_amounts[result.name]

        kinds = Account.AccountType
        operating = self.balances[self.sections.OPERATING.name]
        self.result_amounts[self.results.GROSS_PROFIT.name] = -sum(
            operating.get(kind.value, 0)
            for kind in (kinds.OPERATING_REVENUE, kinds.OPERATING_EXPENSE)
        )
        profit = subtotal(self.results.OPERATING_PROFIT, 0, self.sections.OPERATING)
        for result, section in (
            (self.results.PROFIT_BEFORE_FINANCING_AND_TAXES, self.sections.INVESTING),
            (self.results.PROFIT_BEFORE_TAXES, self.sections.FINANCING),
            (self.results.CONTINUING_PROFIT, self.sections.INCOME_TAXES),
            (self.results.PROFIT, self.sections.DISCONTINUED_OPERATIONS),
        ):
            profit = subtotal(result, profit, section)

        self.printout = (
            self._print_title(),
            *self._print_operating(),
            self._print_section(self.sections.INVESTING, -1),
            self._print_result(self.results.PROFIT_BEFORE_FINANCING_AND_TAXES),
            self._print_section(self.sections.FINANCING, -1),
            self._print_result(self.results.PROFIT_BEFORE_TAXES),
            self._print_section(self.sections.INCOME_TAXES, -1),
            *self._print_discontinued(),
            self._print_result(self.results.PROFIT, True),
        )

    def __repr__(self) -> str:
        return f"""Operating: {self.result_amounts[self.results.OPERATING_PROFIT.name]},
         Profit: {self.result_amounts[self.results.PROFIT.name]}"""

    def _print_operating(self) -> tuple:
        """The Accounts that make gross profit, gross profit, and the others."""
        kinds = Account.AccountType
        section = self.sections.OPERATING
        lines = self.balances[section.name]
        above = [
            kind.value for kind in (kinds.OPERATING_REVENUE, kinds.OPERATING_EXPENSE)
        ]
        first = {label: lines[label] for label in above if label in lines}
        rest = {label: lines[label] for label in lines if label not in above}
        return (
            self._print_section(section, -1, first),
            self._print_result(self.results.GROSS_PROFIT),
            self._print_lines(rest, -1),
            self._print_result(self.results.OPERATING_PROFIT),
        )

    def _print_discontinued(self) -> tuple:
        section = self.sections.DISCONTINUED_OPERATIONS
        if not self.balances[section.name]:
            return ()
        return (
            self._print_result(self.results.CONTINUING_PROFIT),
            self._print_section(section, -1),
        )

    def _get_sections(
        self,
        start_date: datetime = None,
        end_date: datetime = None,
        full_balance: bool = True,
    ) -> None:
        operating = Account.StatementCategory.OPERATING
        for kind in IncomeStatement.Accounts:
            balances = Account.section_balances(
                self.session, [kind.name], start_date, end_date, full_balance
            )
            self.currencies |= balances["currencies"]
            for category_id, category in balances["categories"].items():
                for account, amount in category["amounts"]:
                    section = (account.statement_category or operating).name
                    label = kind.value if section == operating.name else account.name
                    self._add(section, label, amount, account, (category_id, category))
        refuse_mixed_currencies(self.currencies)
