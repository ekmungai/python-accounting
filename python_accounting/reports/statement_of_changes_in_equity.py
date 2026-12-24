# reports/statement_of_changes_in_equity.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents the movement in an Entity's equity over a period.

IAS 1 and ASC 505-10-50-2 both require a statement of changes in
equity as part of a complete set of financial statements. For each
EQUITY and RECONCILIATION account the statement shows the opening
balance, the movement in the period, and the closing balance, with
the period's net profit going into retained earnings. The closing
balance agrees with the balance sheet's Total Equity for the same
end date. See docs/presentation_mapping.md.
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
class StatementOfChangesInEquity(FinancialStatement):
    """This class represents the Statement of Changes in Equity of a given Entity."""

    Accounts = StrEnum(
        "Accounts",
        {
            a.name: a.value
            for a in [
                Account.AccountType.EQUITY,
                Account.AccountType.RECONCILIATION,
            ]
        },
    )
    """(Account.AccountType): The Account types allowed to be in included in the report."""

    _is_for_a_period = True

    config = "statement_of_changes_in_equity"
    """(str): The configuration section for the report."""

    def __init__(
        self, session, start_date: datetime = None, end_date: datetime = None
    ) -> None:
        self.start_date, self.end_date, _, _ = get_dates(
            session, start_date, end_date
        )
        super().__init__(session)

        self.rows, closing_total_raw, equity_currencies = self._equity_rows(
            session
        )
        """(list): Opening, movement and closing per equity Account,
        presented as positive equity."""

        brought_forward, net_profit = self._net_profit(session, equity_currencies)
        opening_total = sum(row["opening"] for row in self.rows) + brought_forward
        closing_total = (
            opening_total + sum(row["movement"] for row in self.rows) + net_profit
        )

        self.result_amounts[self.results.OPENING_BALANCE.name] = opening_total
        self.result_amounts[self.results.PROFIT_BROUGHT_FORWARD.name] = (
            brought_forward
        )
        self.result_amounts[self.results.NET_PROFIT.name] = net_profit
        self.result_amounts[self.results.CLOSING_BALANCE.name] = closing_total
        self.totals[self.sections.EQUITY.name] = closing_total_raw
        for account_type in self.Accounts:
            closing = sum(
                row["closing"] * -1
                for row in self.rows
                if row["account"].account_type.name == account_type.name
            )
            if closing != 0:
                self.balances[self.sections.EQUITY.name][
                    account_type.value
                ] = closing

        rows = self._print_rows()
        period = (
            f"For the period: "
            f"{self.start_date.strftime(configuration.dates['long'])} to "
            f"{self.end_date.strftime(configuration.dates['long'])}"
        )
        self.width = max(self.width, len(period))
        title = (
            f"\n{self.session.entity.name.center(self.width)}"
            f"\n{self.title.center(self.width)}"
            f"\n{period.center(self.width)}"
        )
        self.printout = (title, rows)

    def _net_profit(self, session, equity_currencies):
        from python_accounting.reports.income_statement import (  # pylint: disable=import-outside-toplevel
            IncomeStatement,
        )

        # The income statement Accounts are read with their opening
        # balances: an income statement Account has no opening Balance,
        # so its opening is the profit earned from the start of the
        # Reporting Period up to the statement's start date. That profit
        # is not yet in any equity Account, so it opens the statement
        # as profit brought forward, and the closing balance still ties
        # to Total Equity when the statement starts mid-period.
        profit = Account.section_balances(
            session, IncomeStatement.Accounts, self.start_date, self.end_date
        )
        # The statement adds net profit to the equity balances, so the
        # currencies of both count, as on the balance sheet. With a
        # reporting currency both are already converted amounts in
        # that currency (#66); without one, unlike currencies are
        # refused rather than added together.
        self.currencies |= equity_currencies | profit["currencies"]
        refuse_mixed_currencies(self.currencies)
        return profit["opening"] * -1, profit["movement"] * -1

    def _equity_rows(self, session):
        balances = Account.section_balances(
            session,
            [Account.AccountType.EQUITY, Account.AccountType.RECONCILIATION],
            self.start_date,
            self.end_date,
        )
        accounts = [
            account
            for category in balances["categories"].values()
            for account in category["accounts"]
        ]
        accounts.sort(key=lambda account: (account.account_code, account.name))

        # Equity balances are credits, so the stored amounts are
        # negative. The rows present them as positive equity, as the
        # balance sheet prints its Equity section.
        rows = [
            {
                "account": account,
                "opening": account.opening * -1,
                "movement": account.movement * -1,
                "closing": account.closing * -1,
            }
            for account in accounts
        ]
        return rows, balances["closing"], balances["currencies"]

    def _print_rows(self):
        brought_forward = self.result_amounts[self.results.PROFIT_BROUGHT_FORWARD.name]
        net_profit = self.result_amounts[self.results.NET_PROFIT.name]
        opening_total = self.result_amounts[self.results.OPENING_BALANCE.name]
        closing_total = self.result_amounts[self.results.CLOSING_BALANCE.name]
        movement_total = closing_total - opening_total
        amount_width = configuration.reports["result_length"] + 1
        names = [row["account"].name for row in self.rows] + [
            "Profit brought forward",
            "Net profit for the period",
            "Total Equity",
        ]
        name_width = max(len(name) for name in names) + len(self.indent)
        self.width = max(getattr(self, "width", 45), name_width + amount_width * 3)

        def line(name, opening, movement, closing):
            return (
                f"\n{self.indent}{name:<{name_width - len(self.indent)}}"
                f"{opening:>{amount_width}}"
                f"{movement:>{amount_width}}"
                f"{closing:>{amount_width}}"
            )

        content = line("", "Opening", "Movement", "Closing")
        for row in self.rows:
            content += line(
                row["account"].name, row["opening"], row["movement"], row["closing"]
            )
        if brought_forward != 0:
            content += line(
                "Profit brought forward", brought_forward, "", brought_forward
            )
        content += line("Net profit for the period", "", net_profit, "")
        content += f"\n{self.subtotal:>{self.width}}"
        content += line("Total Equity", opening_total, movement_total, closing_total)
        content += f"\n{self.grandtotal:>{self.width}}"
        return content

    def to_dict(self) -> dict:
        """
        The report as plain data (see `FinancialStatement.to_dict`), with the opening
        balance, movement and closing balance of each equity Account under `rows`, equity
        positive.

        Returns:
            dict: The report.
        """
        data = super().to_dict()
        data["rows"] = [
            {
                "id": row["account"].id,
                "code": row["account"].account_code,
                "name": row["account"].name,
                **{
                    key: self._amount(row[key])
                    for key in ("opening", "movement", "closing")
                },
            }
            for row in self.rows
        ]
        return data

    def __repr__(self) -> str:
        return f"""Opening: {self.result_amounts[self.results.OPENING_BALANCE.name]},
         Net Profit: {self.result_amounts[self.results.NET_PROFIT.name]},
         Closing: {self.result_amounts[self.results.CLOSING_BALANCE.name]}"""
