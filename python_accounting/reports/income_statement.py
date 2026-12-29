# reports/income_statement.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents the financial performance of an Entity for a given period.

"""

from decimal import Decimal
from datetime import datetime
from enum import StrEnum
from python_accounting.config import config as configuration
from python_accounting.models import Account
from python_accounting.reports.financial_statement import FinancialStatement
from python_accounting.utils.dates import get_dates


class IncomeStatement(FinancialStatement):
    """
    This class represents the Income Statement/Profit and Loss of a given Entity."""

    Accounts = StrEnum(
        "Accounts",
        {
            account_type: Account.AccountType[account_type].value
            for section in configuration.reports["income_statement"]["sections"].values()
            for account_type in section["account_types"]
        },
    )
    """(Account.AccountType): The Account types allowed to be in included in the report."""

    is_for_a_period = True

    config = "income_statement"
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

        # gross profit
        self.result_amounts[self.results.GROSS_PROFIT.name] = (
            self.totals[self.sections.OPERATING_REVENUES.name]
            + self.totals[self.sections.OPERATING_EXPENSES.name]
        ) * -1

        # total revenue
        self.result_amounts[self.results.TOTAL_REVENUE.name] = (
            self.result_amounts[self.results.GROSS_PROFIT.name]
            + self.totals[self.sections.NON_OPERATING_REVENUES.name] * -1
        )

        # total expenses
        self.result_amounts[self.results.TOTAL_EXPENSES.name] = self.totals[
            self.sections.NON_OPERATING_EXPENSES.name
        ]

        # net profit
        self.result_amounts[self.results.NET_PROFIT.name] = (
            self.result_amounts[self.results.TOTAL_REVENUE.name]
            - self.totals[self.sections.NON_OPERATING_EXPENSES.name]
        )

        self.printout = (
            self._print_title(),
            self._print_section(self.sections.OPERATING_REVENUES, -1),
            self._print_section(self.sections.OPERATING_EXPENSES),
            self._print_result(self.results.GROSS_PROFIT),
            self._print_section(self.sections.NON_OPERATING_REVENUES, -1),
            self._print_result(self.results.TOTAL_REVENUE),
            self._print_section(self.sections.NON_OPERATING_EXPENSES),
            self._print_result(self.results.TOTAL_EXPENSES),
            self._print_result(self.results.NET_PROFIT, True),
        )

    def __repr__(self) -> str:
        return f"""Revenue: {self.result_amounts[self.results.TOTAL_REVENUE.name]},
         Gross Profit: {self.result_amounts[self.results.GROSS_PROFIT.name]},
         Net Profit: {self.result_amounts[self.results.NET_PROFIT.name]}"""

    @staticmethod
    def net_profit(
        session, start_date: datetime = None, end_date: datetime = None
    ) -> Decimal:
        # pylint: disable=line-too-long
        """
        Get the value of net profit for the given period.

        Args:
            session (Session): The accounting session to which the report belongs.
            start_date (datetime): The earliest transaction date for Transaction amounts to be included in the report.
            end_date (datetime): The latest transaction date for Transaction amounts to be included in the report.

        Returns:
            Decimal: The net profit or loss for the Entity for the period.

        """
        # pylint: enable=line-too-long
        # L8: full_balance=False, matching the income statement's own use
        # in __init__. The two statements must agree on net profit; with
        # True here they could disagree if income statement accounts ever
        # carried opening balances (Balance.validate rejects those today,
        # so the value is unchanged, but the agreement no longer relies
        # on that guard).
        return (
            IncomeStatement.profit_balances(session, start_date, end_date)["closing"] * -1
        )

    @staticmethod
    def profit_balances(
        session, start_date: datetime = None, end_date: datetime = None
    ) -> dict:
        """
        The section balances of every income statement Account for the period, from which
        net_profit is taken.

        Args:
            session (Session): The accounting session to which the report belongs.
            start_date (datetime): The earliest transaction date for Transaction amounts.
            end_date (datetime): The latest transaction date for Transaction amounts.

        Returns:
            dict: The balances, as `Account.section_balances` returns them.
        """
        return Account.section_balances(
            session,
            IncomeStatement.Accounts,
            start_date,
            end_date,
            False,
        )
