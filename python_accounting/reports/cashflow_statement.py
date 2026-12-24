# reports/cashflow_statement.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents the movement of liquid funds of an Entity.

"""
from collections import defaultdict
from datetime import datetime

from python_accounting.reports.financial_statement import (
    FinancialStatement,
    refuse_mixed_currencies,
)
from python_accounting.config import config
from python_accounting.utils.cash_flows import exchange_on_cash, pairs, settled_pairs
from python_accounting.utils.dates import get_dates
from python_accounting.models import Account


# pylint: disable=too-few-public-methods
class CashflowStatement(FinancialStatement):
    # pylint: disable=line-too-long
    """
    This class represents the movement of balances of Balance Sheet accounts during the given period.

    Investing and financing that moved no cash is left out of the sections (IAS 7.43), such as
    equipment bought on credit or with a loan. It is listed under `non_cash` instead. When a
    Supplier Bill for equipment is paid, and the payment assigned to it, the payment is
    investing.
    """

    _is_for_a_period = True

    config = "cashflow_statement"
    """config (str): The configuration section for the report."""

    sub_sections: dict
    """sub_sections (dict): The categories of the contents of the sections of the report."""

    non_cash: list
    """non_cash (list): The investing and financing that moved no cash: for each pair of Account types, the `debit` and `credit` type and the `amount`."""

    _exchange_on_cash = 0

    # pylint: enable=line-too-long
    def __init__(
        self, session, start_date: datetime = None, end_date: datetime = None
    ) -> None:
        self.start_date, self.end_date, _, _ = get_dates(session, start_date, end_date)
        super().__init__(session)

        self.sub_sections = {
            k: v["sub_sections"]
            for k, v in config.reports[self.config]["sections"].items()
        }

        self._get_sections(self.start_date, self.end_date, False)

        cash_balances = Account.section_balances(
            self.session,
            [Account.AccountType.BANK],
            start_date,
            end_date,
            True,
        )
        self.currencies |= cash_balances["currencies"]
        refuse_mixed_currencies(self.currencies)

        # Beginning cash balance
        self.balances["NET_CASH_FLOW"]["Beginning Cash Balance"] = cash_balances[
            "opening"
        ]

        # Net Cash Flow
        # L9: sum the section totals explicitly, excluding the net key
        # itself. The old sum over all of self.totals.values() included
        # self.totals["NET_CASH_FLOW"], which was correct only because
        # that entry was still 0 at this point; any earlier population
        # would have double counted it.
        self.balances["NET_CASH_FLOW"]["Net Cash Flow"] = self.totals[
            "NET_CASH_FLOW"
        ] = sum(
            total
            for key, total in self.totals.items()
            if key != self.sections.NET_CASH_FLOW.name
        )

        # Exchange differences on foreign currency cash are not cash flows (IAS 7.28).
        if self._exchange_on_cash != 0:
            self.balances["NET_CASH_FLOW"][
                "Exchange Differences on Cash"
            ] = self._exchange_on_cash

        # Ending Cash Balance
        self.result_amounts[self.results.END_CASH_BALANCE.name] = (
            self.balances["NET_CASH_FLOW"]["Beginning Cash Balance"]
            + self.balances["NET_CASH_FLOW"]["Net Cash Flow"]
            + self._exchange_on_cash
        )

        # Cashbook Balance
        self.result_amounts[self.results.CASHBOOK_BALANCE.name] = cash_balances[
            "closing"
        ]
        self.printout = (
            self._print_title(),
            self._print_section(self.sections.OPERATING_CASH_FLOW),
            self._print_total(self.sections.OPERATING_CASH_FLOW),
            self._print_section(self.sections.INVESTMENT_CASH_FLOW),
            self._print_total(self.sections.INVESTMENT_CASH_FLOW),
            self._print_section(self.sections.FINANCING_CASH_FLOW),
            self._print_total(self.sections.FINANCING_CASH_FLOW),
            self._print_section(self.sections.NET_CASH_FLOW),
            self._print_result(self.results.END_CASH_BALANCE, True),
            self._print_result(self.results.CASHBOOK_BALANCE, True),
            *([self._print_non_cash()] if self.non_cash else []),
        )

    def __repr__(self) -> str:
        return f"""Operating: {self.totals[self.sections.OPERATING_CASH_FLOW.name]},
         Investing: {self.totals[self.sections.INVESTMENT_CASH_FLOW.name]},
         Financing: {self.totals[self.sections.FINANCING_CASH_FLOW.name]},
         Net: {self.totals[self.sections.NET_CASH_FLOW.name]}"""

    def _get_sections(
        self,
        start_date: datetime = None,
        end_date: datetime = None,
        full_balance: bool = True,
    ) -> None:
        definitions = config.reports[self.config]["sub_sections"]
        flows = {}
        for sub_sections in self.sub_sections.values():
            for sub_section in sub_sections:
                balances = Account.section_balances(
                    self.session,
                    definitions[sub_section]["account_types"],
                    start_date,
                    end_date,
                    full_balance,
                )
                self.currencies |= balances["currencies"]
                # L7: the cashflow display sign is applied here, in
                # this report's own state. section_balances returns
                # the true movement; the old code read a movement
                # that had already been negated onto the account
                # object, so the sign lived in shared state.
                flows[sub_section] = balances["movement"] * -1
        refuse_mixed_currencies(self.currencies)

        for sub_section, adjustment in self._adjustments().items():
            flows[sub_section] = flows.get(sub_section, 0) + adjustment
        for section, sub_sections in self.sub_sections.items():
            for sub_section in sub_sections:
                if flows[sub_section] != 0:
                    label = definitions[sub_section]["label"]
                    self.balances[section][label] = flows[sub_section]
                    self.totals[section] += flows[sub_section]

    def _adjustments(self) -> dict:
        """What to add to each sub section so that it only holds cash flows."""
        definitions = config.reports[self.config]["sub_sections"]
        owner = {
            account_type: sub_section
            for sub_sections in self.sub_sections.values()
            for sub_section in sub_sections
            for account_type in definitions[sub_section]["account_types"]
        }
        profit = set(definitions["NET_PROFIT"]["account_types"])
        # Net profit stays as it is on the income statement. What is in it without having
        # moved cash is a line of its own.
        owner.update(dict.fromkeys(profit, "NON_CASH_ITEMS"))
        outside = {
            account_type
            for section in ("INVESTMENT_CASH_FLOW", "FINANCING_CASH_FLOW")
            for sub_section in self.sub_sections[section]
            for account_type in definitions[sub_section]["account_types"]
        }
        cash = Account.AccountType.BANK.name
        depreciation = set(definitions["PROVISIONS"]["account_types"])

        settled, settled_in_period = settled_pairs(
            self.session, self.start_date, self.end_date
        )
        adjustments = defaultdict(int)
        self.non_cash = []
        for (post, folio), amount in sorted(
            pairs(self.session, self.start_date, self.end_date).items()
        ):
            if cash in (post, folio) or not outside & {post, folio} or post == folio:
                continue
            # Both sides are in the movements, with opposite signs.
            adjustments[owner[post]] += amount
            adjustments[owner[folio]] -= amount
            if (profit | depreciation) & {post, folio}:
                continue
            # What was paid for within the period did move cash, and is in its section.
            without_cash = abs(amount) - sum(
                abs(settled_in_period.get(pair, 0))
                for pair in ((post, folio), (folio, post))
            )
            if without_cash > 0:
                debit, credit = (post, folio) if amount > 0 else (folio, post)
                self.non_cash.append(
                    {
                        "debit": Account.AccountType[debit].value,
                        "credit": Account.AccountType[credit].value,
                        "amount": without_cash,
                    }
                )

        # Settling such a Transaction is when its cash moves.
        for (post, folio), amount in settled.items():
            if folio in outside:
                adjustments[owner[post]] -= amount
                adjustments[owner[folio]] += amount

        self._exchange_on_cash = exchange_on_cash(
            self.session, self.start_date, self.end_date
        )
        adjustments["NON_CASH_ITEMS"] -= self._exchange_on_cash
        return adjustments

    def to_dict(self) -> dict:
        """
        The report as plain data (see `FinancialStatement.to_dict`). The amounts of the
        sections are cash flows, received positive and paid negative. Investing and
        financing that moved no cash is under `non_cash`.

        Returns:
            dict: The report.
        """
        data = super().to_dict()
        data["non_cash"] = [
            {**item, "amount": self._amount(item["amount"])} for item in self.non_cash
        ]
        return data

    def _print_non_cash(self) -> str:
        content = "\nInvesting and Financing without Cash"
        for item in self.non_cash:
            label = f"\n{self.indent}{item['debit']} / {item['credit']}"
            # The two types together can be wider than the report.
            content += f"{label} {item['amount']:>{max(self.width - len(label), 1)}}"
        return content

    def _print_section(self, section, factor=1) -> str:
        content = f"\n{section.value}"
        for sub_section, total in self.balances[section.name].items():
            label = f"\n{self.indent}{sub_section}"
            content += f"{label}{total * factor:>{self.width - len(label) + 1}}"
        return content
