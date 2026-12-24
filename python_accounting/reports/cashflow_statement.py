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


# pylint: disable=too-few-public-methods,too-many-instance-attributes
class CashflowStatement(FinancialStatement):
    # pylint: disable=line-too-long
    """
    This class represents the movement of balances of Balance Sheet accounts during the given period.

    Investing and financing that moved no cash is left out of the sections (IAS 7.43), such as
    equipment bought on credit or with a loan. It is listed under `non_cash` instead. When a
    Supplier Bill for equipment is paid, and the payment assigned to it, the payment is
    investing.

    With `ifrs_18`, it follows IAS 7 as IFRS 18 changes it for years starting on or after
    1 January 2027: it starts from operating profit, interest and dividends received are
    investing and interest paid is financing. The Accounts say which they are with their
    `statement_category`.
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
        self,
        session,
        start_date: datetime = None,
        end_date: datetime = None,
        ifrs_18: bool = False,
    ) -> None:
        self.start_date, self.end_date, _, _ = get_dates(session, start_date, end_date)
        super().__init__(session)

        self.ifrs_18 = ifrs_18
        self.sub_sections = {
            k: list(v["sub_sections"])
            for k, v in config.reports[self.config]["sections"].items()
        }
        self._labels = {
            k: v["label"]
            for k, v in config.reports[self.config]["sub_sections"].items()
        }
        if ifrs_18:
            self._split_net_profit()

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

    def _split_net_profit(self) -> None:
        """Gives each category of income and expenses a line, in place of net profit."""
        categories = config.reports[self.config]["statement_categories"]
        for category, (section, label) in categories.items():
            self._labels[category] = label
            sub_sections = self.sub_sections[section]
            if category == "OPERATING":
                sub_sections[sub_sections.index("NET_PROFIT")] = category
            else:
                sub_sections.append(category)

    def _group(self, account_type, category) -> str:
        """What the statement knows an Account by, from the names of its type and category."""
        if category is not None and category.startswith("OCI"):
            return "OCI"
        if self.ifrs_18 and account_type in self._profit_types:
            return category or "OPERATING"
        return account_type

    @property
    def _profit_types(self) -> list:
        return config.reports[self.config]["sub_sections"]["NET_PROFIT"][
            "account_types"
        ]

    def _get_sections(
        self,
        start_date: datetime = None,
        end_date: datetime = None,
        full_balance: bool = True,
    ) -> None:
        flows = defaultdict(int)
        for sub_section, content in config.reports[self.config]["sub_sections"].items():
            balances = Account.section_balances(
                self.session,
                content["account_types"],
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
            if self.ifrs_18 and sub_section == "NET_PROFIT":
                for category in balances["categories"].values():
                    for account, amount in category["amounts"]:
                        flows[self._account_group(account)] -= amount
            else:
                flows[sub_section] -= balances["movement"]
        refuse_mixed_currencies(self.currencies)

        for sub_section, adjustment in self._adjustments().items():
            flows[sub_section] += adjustment
        for section, sub_sections in self.sub_sections.items():
            for sub_section in sub_sections:
                if flows[sub_section] != 0:
                    label = self._labels[sub_section]
                    self.balances[section][label] = flows[sub_section]
                    self.totals[section] += flows[sub_section]

    def _account_group(self, account) -> str:
        category = account.statement_category
        return self._group(account.account_type.name, category and category.name)

    def _owners(self) -> dict:
        """The sub section each group of Accounts is adjusted in."""
        definitions = config.reports[self.config]["sub_sections"]
        owners = {
            account_type: sub_section
            for sub_section, content in definitions.items()
            for account_type in content["account_types"]
        }
        owners["OCI"] = owners[Account.AccountType.EQUITY.name]
        # Profit stays as it is on the income statement. What is in it without having
        # moved cash is a line of its own.
        if self.ifrs_18:
            categories = config.reports[self.config]["statement_categories"]
            owners.update({category: category for category in categories})
            owners["OPERATING"] = "NON_CASH_ITEMS"
        else:
            owners.update(dict.fromkeys(self._profit_types, "NON_CASH_ITEMS"))
        return owners

    def _adjustments(self) -> dict:
        """What to add to each sub section so that it only holds cash flows."""
        owners = self._owners()
        outside = {
            group
            for group, sub_section in owners.items()
            for section in ("INVESTMENT_CASH_FLOW", "FINANCING_CASH_FLOW")
            if sub_section in self.sub_sections[section]
        }
        cash = Account.AccountType.BANK.name
        # Entries with one of these are not investing or financing transactions, but profit
        # and losses, depreciation and revaluations.
        undisclosed = {
            "OCI",
            *self._profit_types,
            *config.reports[self.config]["statement_categories"],
            *config.reports[self.config]["sub_sections"]["PROVISIONS"]["account_types"],
        }

        settled, settled_in_period = settled_pairs(
            self.session, self.start_date, self.end_date, self._group
        )
        adjustments = defaultdict(int)
        self.non_cash = []
        for (post, folio), amount in sorted(
            pairs(self.session, self.start_date, self.end_date, self._group).items()
        ):
            if cash in (post, folio) or not outside & {post, folio} or post == folio:
                continue
            # Both sides are in the movements, with opposite signs.
            adjustments[owners[post]] += amount
            adjustments[owners[folio]] -= amount
            if undisclosed & {post, folio}:
                continue
            # What was paid for within the period did move cash, and is in its section.
            without_cash = abs(amount) - sum(
                abs(settled_in_period.get(pair, 0))
                for pair in ((post, folio), (folio, post))
            )
            if without_cash > 0:
                sides = (post, folio) if amount > 0 else (folio, post)
                self.non_cash.append(
                    {
                        "debit": Account.AccountType[sides[0]].value,
                        "credit": Account.AccountType[sides[1]].value,
                        "amount": without_cash,
                    }
                )

        # Settling such a Transaction is when its cash moves.
        for (post, folio), amount in settled.items():
            if folio in outside:
                adjustments[owners[post]] -= amount
                adjustments[owners[folio]] += amount

        self._exchange_on_cash = exchange_on_cash(
            self.session, self.start_date, self.end_date
        )
        if self._exchange_on_cash != 0:
            differences = self.session.get(
                Account, self.session.entity.exchange_differences_account_id
            )
            adjustments[
                owners[self._account_group(differences)]
            ] -= self._exchange_on_cash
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
