# reports/financial_statement.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents an abstraction of a financial statement. The library
produces the primary financial statements in a presentation consistent
with US GAAP (ASC 205, 210, 220, 230, 505) and IFRS (IAS 1, IAS 7);
docs/presentation_mapping.md maps each statement to the standard
paragraphs and lists the gaps and the parts left to the preparer.

"""
import json
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from sqlalchemy import select
from sqlalchemy.orm.session import Session
from python_accounting.config import config as configuration
from python_accounting.exceptions import (
    MixedCurrencyError,
    UnreportedAccountTypeError,
)
from python_accounting.models import Account, Currency
from python_accounting.utils.rounding import money_quantize


def refuse_mixed_currencies(currencies) -> None:
    """
    Refuse to add up amounts in more than one currency (M10).

    A report that added them together would present unlike amounts as one
    total. Only the Accounts a report actually adds up count: an Account in
    another currency that the report leaves out, or whose balance is zero,
    does not block it. Amounts converted to the Entity's reporting currency
    count as that currency (#66), so the reports of an Entity with a
    reporting currency are not refused.

    Args:
        currencies (set): The codes of the currencies of the amounts added up.

    Raises:
        MixedCurrencyError: If there is more than one currency, naming them.
    """
    if len(currencies) > 1:
        raise MixedCurrencyError(currencies)


def report_currency(session, currencies):
    """The Currency of a report's amounts, None if it has no amounts or reporting Currency."""
    if session.entity.currency is not None:
        return session.entity.currency
    if len(currencies) != 1:
        return None
    return session.scalars(
        select(Currency)
        .where(Currency.entity_id == session.entity.id)
        .where(Currency.code == next(iter(currencies)))
    ).first()


def report_header(session, currencies) -> dict:
    """What the data of every report starts with: its Entity and the currency's code."""
    currency = report_currency(session, currencies)
    return {
        "entity": {"id": session.entity.id, "name": session.entity.name},
        "currency": currency.code if currency else None,
    }


def amount_text(session, currencies, amount) -> str:
    """An amount of a report as text, rounded to the decimal places of its currency."""
    currency = report_currency(session, currencies)
    places = currency.decimal_places if currency else None
    return f"{money_quantize(Decimal(amount), places):f}"


# pylint: disable=too-few-public-methods
# pylint: disable=too-many-instance-attributes
class FinancialStatement:
    # pylint: disable=line-too-long
    """This class is an abstract representation of a Financial Statement, in a presentation consistent with US GAAP (ASC 205, 210, 220, 230, 505) and IFRS (IAS 1, IAS 7); see docs/presentation_mapping.md."""

    config: str
    """(str): The configuration section for the report."""
    end_date: datetime
    """(datetime): The latest transaction date for Transaction amounts to be included in the report."""

    is_for_a_period = False
    """(bool): Whether the report is on a period, rather than as at its end date."""

    # printing
    printout: tuple
    """(tuple): The sections to be printed out."""
    width: int
    """(int): The width of the report printout."""
    indent: str = " " * configuration.reports["indent_length"]
    """(str): The indent between report sections."""
    subtotal: str = "_" * configuration.reports["result_length"]
    """(str): The underline for report subtotals."""
    grandtotal: str = "=" * configuration.reports["result_length"]
    """(str): The underline for report grand totals."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.currencies = set()
        """(set): The codes of the currencies of the Accounts the report adds up."""
        self.title = configuration.reports[self.config]["title"]
        self.layout = []
        """(list): What the report prints below its title, in order: for each line, whether it is a heading, line, total or grandtotal, its label and its amount."""

        # Financial Statement Sections
        self.sections = StrEnum(
            "Sections",
            {
                k: v["label"]
                for k, v in configuration.reports[self.config]["sections"].items()
            },
        )
        """(StrEnum): The sections of the report."""

        # Financial Statement Results
        self.results = StrEnum(
            "Results",
            dict(configuration.reports[self.config]["results"].items()),
        )
        """(StrEnum): The results of the report."""

        section_names = [section.name for section in self.sections]

        self.accounts = {k: {} for k in section_names}
        """(dict): The Accounts in the sections of the report, by Account category."""
        self.balances = {k: {} for k in section_names}
        """(dict): The total balances of the Accounts in the sections of the report, by Account category."""
        self.totals = {k: 0 for k in section_names}
        """(dict): The Total balances of Accounts in the sections of the report."""
        self.result_amounts = {}
        """(dict): The amounts results of the report."""

        self.balances.update({"debit": 0, "credit": 0})

    def _add(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self, section, label, amount, account, category
    ) -> None:
        """Adds an Account's amount to a line of a section."""
        category_id, category = category
        self.totals[section] += amount
        self.balances[section][label] = self.balances[section].get(label, 0) + amount
        line = (
            self.accounts[section]
            .setdefault(label, {})
            .setdefault(
                category_id,
                {**category, "total": 0, "accounts": [], "amounts": []},
            )
        )
        line["total"] += amount
        line["accounts"].append(account)
        line["amounts"].append((account, amount))

    def _refuse_unreported_types(self, *reports) -> None:
        """
        Refuse to leave out an Account type that has a balance.

        A type added to the configuration has to be added to the report sections as well.
        Without this check its amounts would be missing and the report not balance.

        Args:
            *reports (str): The configuration sections of the reports that together show
                every Account type.

        Raises:
            UnreportedAccountTypeError: If a type in none of their sections has a balance.
        """
        reported = {
            account_type
            for report in reports
            for section in configuration.reports[report]["sections"].values()
            for account_type in section["account_types"]
        }
        types = [
            kind.name for kind in Account.AccountType if kind.name not in reported
        ]
        if types and (
            categories := Account.section_balances(
                self.session, types, None, self.end_date
            )["categories"]
        ):
            raise UnreportedAccountTypeError(
                sorted(
                    {
                        account.account_type.name
                        for category in categories.values()
                        for account in category["accounts"]
                    }
                ),
                reports,
            )

    def to_dict(self) -> dict:
        # pylint: disable=line-too-long
        """
        The report as plain data, ready for `json.dumps`.

        Amounts are strings, so no digit is lost to a float, rounded to the decimal places of
        their currency. The amounts of the sections are as the Ledger holds them, debits
        positive; the results are as the report prints them.

        Returns:
            dict: The report.
                - report (str): The configuration section of the report, e.g. balance_sheet.
                - title (str): The title of the report.
                - entity (dict): The id and name of the Entity.
                - currency (str): The code of the currency of the amounts, None if there are none.
                - start_date (str): The ISO 8601 date the report starts on, for a report on a period.
                - end_date (str): The ISO 8601 date the report ends on.
                - sections (dict): The label, total and lines of each section. A line has its label, amount and Accounts.
                - results (dict): The label and amount of each result.
        """
        # pylint: enable=line-too-long
        data = {
            "report": self.config,
            "title": self.title,
            **report_header(self.session, self.currencies),
            "end_date": self.end_date.date().isoformat(),
            "sections": {
                section.name: {
                    "label": section.value,
                    "total": self._amount(self.totals[section.name]),
                    "lines": [
                        self._line(section.name, label, amount)
                        for label, amount in self.balances[section.name].items()
                    ],
                }
                for section in self.sections
            },
            "results": {
                result.name: {
                    "label": result.value,
                    "amount": self._amount(self.result_amounts[result.name]),
                }
                for result in self.results
                if result.name in self.result_amounts
            },
        }
        if self.is_for_a_period:
            data["start_date"] = self.start_date.date().isoformat()
        return data

    def to_json(self, **kwargs) -> str:
        """
        The report as JSON (see `to_dict`).

        Args:
            **kwargs: Passed on to `json.dumps`, e.g. `indent=2`.

        Returns:
            str: The JSON document.
        """
        return json.dumps(self.to_dict(), **kwargs)

    def _amount(self, amount) -> str:
        return amount_text(self.session, self.currencies, amount)

    def _line(self, section, label, amount) -> dict:
        return {
            "label": label,
            "amount": self._amount(amount),
            "accounts": [
                {
                    "id": account.id,
                    "code": account.account_code,
                    "name": account.name,
                    "category": category["name"],
                    "amount": self._amount(account_amount),
                }
                for category in self.accounts[section].get(label, {}).values()
                for account, account_amount in category["amounts"]
            ],
        }

    def __str__(self) -> str:
        template = "{}\n" * len(self.printout)
        return template.format(*self.printout)

    def _get_sections(
        self,
        start_date: datetime = None,
        end_date: datetime = None,
        full_balance: bool = True,
    ) -> None:
        for section, content in configuration.reports[self.config]["sections"].items():
            for account_type in content["account_types"]:
                balances = Account.section_balances(
                    self.session, [account_type], start_date, end_date, full_balance
                )
                self.currencies |= balances["currencies"]
                account_type = Account.AccountType[account_type].value
                if balances["closing"] != 0:
                    self.accounts[section][account_type] = balances["categories"]
                    self.balances[section][account_type] = balances["closing"]
                    self.totals[section] += balances["closing"]
                    self.balances[
                        "debit" if balances["closing"] >= 0 else "credit"
                    ] += balances["closing"]
        # M10: the sections are added together, so each section passing on
        # its own is not enough.
        refuse_mixed_currencies(self.currencies)

    def _print_title(self) -> str:
        # pylint: disable=line-too-long
        period = (
            f"""For the period: {self.start_date.strftime(configuration.dates['long'])} to {self.end_date.strftime(configuration.dates['long'])}"""
            if hasattr(self, "start_date")
            else f"As at {self.end_date.strftime(configuration.dates['long'])}"
        )
        self.width = max(len(period), 45)
        return f"""\n{self.session.entity.name.center(self.width)}\n{self.title.center(self.width)}\n{period.center(self.width)}"""

    def _print_section(self, section, factor=1, lines=None) -> str:
        if lines is None:
            lines = self.balances[section.name]
        return self._print_heading(section.value) + self._print_lines(lines, factor)

    def _print_heading(self, heading) -> str:
        self.layout.append(("heading", heading, None))
        return f"\n{heading}"

    def _print_lines(self, lines, factor=1) -> str:
        content = ""
        for line, balance in lines.items():
            self.layout.append(("line", line, balance * factor))
            label = f"\n{self.indent}{line}"
            content += f"{label}{self._aligned(balance * factor, len(label) - 1)}"
        return content

    def _aligned(self, amount, used: int) -> str:
        """An amount at the right of a line that has `used` characters, after a space."""
        return f" {amount:>{max(self.width - used - 1, 1)}}"

    def _print_result(self, result, grandtotal=False, factor=1) -> str:
        return self._print_sum(
            str(result), self.result_amounts[result.name] * factor, grandtotal
        )

    def _print_total(self, section, factor=1, grandtotal=False) -> str:
        return self._print_sum(
            f"Total {section.value}", self.totals[section.name] * factor, grandtotal
        )

    def _print_sum(self, label, amount, grandtotal) -> str:
        self.layout.append(("grandtotal" if grandtotal else "total", label, amount))
        underline = f"{self.grandtotal:>{self.width}}" if grandtotal else ""
        return (
            f"{self.subtotal:>{self.width}}\n"
            f"{label}{self._aligned(amount, len(label))}\n"
            f"{underline}"
        )
