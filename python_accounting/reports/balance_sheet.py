# reports/balance_sheet.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents the financial position of an Entity.

"""

from datetime import datetime
from enum import StrEnum
from python_accounting.config import config as configuration
from python_accounting.utils.dates import get_dates
from python_accounting.reports.financial_statement import (
    FinancialStatement,
    refuse_mixed_currencies,
)

from python_accounting.models import Account


# pylint: disable=too-few-public-methods
class BalanceSheet(FinancialStatement):
    """This class represents Financial Position/Balance Sheet of a given Entity."""

    Accounts = StrEnum(
        "Accounts",
        {
            a.name: a.value
            for a in [
                Account.AccountType.NON_CURRENT_ASSET,
                Account.AccountType.CONTRA_ASSET,
                Account.AccountType.INVENTORY,
                Account.AccountType.BANK,
                Account.AccountType.CURRENT_ASSET,
                Account.AccountType.RECEIVABLE,
                Account.AccountType.NON_CURRENT_LIABILITY,
                Account.AccountType.CONTROL,
                Account.AccountType.CURRENT_LIABILITY,
                Account.AccountType.PAYABLE,
                Account.AccountType.EQUITY,
                Account.AccountType.RECONCILIATION,
            ]
        },
    )
    """(Account.AccountType): The Account types allowed to be in included in the report."""

    config = "balance_sheet"
    """(str): The configuration section for the report."""

    def __init__(self, session, end_date: datetime = None) -> None:
        from python_accounting.reports.income_statement import (  # pylint: disable=import-outside-toplevel
            IncomeStatement,
        )

        self.start_date, self.end_date, _, _ = get_dates(session, None, end_date)
        super().__init__(session)

        self._get_sections(None, self.end_date)

        # Current and non-current subtotals (IAS 1; under US GAAP the
        # classified balance sheet is common practice, ASC 210). The
        # classification of account types is configuration, so a
        # deployment can move a type between the groups. Liability
        # subtotals keep the section's sign and print with factor -1,
        # as the section total does.
        classification = configuration.reports[self.config]["classification"]
        for result, section, group in (
            (self.results.CURRENT_ASSETS, self.sections.ASSETS, "current_assets"),
            (
                self.results.NON_CURRENT_ASSETS,
                self.sections.ASSETS,
                "non_current_assets",
            ),
            (
                self.results.CURRENT_LIABILITIES,
                self.sections.LIABILITIES,
                "current_liabilities",
            ),
            (
                self.results.NON_CURRENT_LIABILITIES,
                self.sections.LIABILITIES,
                "non_current_liabilities",
            ),
        ):
            self.result_amounts[result.name] = sum(
                self.balances[section.name].get(
                    Account.AccountType[account_type].value, 0
                )
                for account_type in classification[group]
            )

        # Net Assets
        self.result_amounts[self.results.NET_ASSETS.name] = (
            self.totals[self.sections.ASSETS.name]
            - self.totals[self.sections.LIABILITIES.name] * -1
        )

        # Net Profit
        profit = IncomeStatement.profit_balances(session, self.start_date, self.end_date)
        # M10: net profit is added into equity, so its currencies count too.
        self.currencies |= profit["currencies"]
        refuse_mixed_currencies(self.currencies)
        net_profit = profit["closing"] * -1
        # L8: the credit bucket is no longer adjusted here. The old code
        # added net_profit to self.balances["credit"], so the bucket no
        # longer matched the printed sections (it read -490 where the
        # sections sum to -290). The adjusted figure fed no result -- its
        # only consumer was the test asserting the mutated bucket -- so
        # there is no local variable to keep; the mutation is removed.

        # Total Equity
        self.result_amounts[self.results.TOTAL_EQUITY.name] = (
            +self.totals[self.sections.EQUITY.name] * -1 + net_profit
        )

        self.printout = (
            self._print_title(),
            self._print_section(self.sections.ASSETS),
            self._print_result(self.results.CURRENT_ASSETS),
            self._print_result(self.results.NON_CURRENT_ASSETS),
            self._print_total(self.sections.ASSETS),
            self._print_section(self.sections.LIABILITIES, -1),
            self._print_result(self.results.CURRENT_LIABILITIES, factor=-1),
            self._print_result(self.results.NON_CURRENT_LIABILITIES, factor=-1),
            self._print_total(self.sections.LIABILITIES, -1),
            self._print_result(self.results.NET_ASSETS, True),
            self._print_section(self.sections.EQUITY, -1),
            self._print_result(self.results.TOTAL_EQUITY, True),
        )

    def __repr__(self) -> str:
        return f"""Assets: {abs(self.totals[self.sections.ASSETS.name])},
         Liabilities: {abs(self.totals[self.sections.LIABILITIES.name])},
         Equity: {abs(self.result_amounts[self.results.TOTAL_EQUITY.name])}"""
