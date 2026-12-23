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
from datetime import datetime
from enum import StrEnum
from sqlalchemy.orm.session import Session
from python_accounting.config import config as configuration
from python_accounting.exceptions import MixedCurrencyError
from python_accounting.models import Account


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


# pylint: disable=too-few-public-methods
# pylint: disable=too-many-instance-attributes
class FinancialStatement:
    # pylint: disable=line-too-long
    """This class is an abstract representation of a Financial Statement, in a presentation consistent with US GAAP (ASC 205, 210, 220, 230, 505) and IFRS (IAS 1, IAS 7); see docs/presentation_mapping.md."""

    config: str
    """(str): The configuration section for the report."""
    end_date: datetime
    """(datetime): The latest transaction date for Transaction amounts to be included in the report."""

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

    def _print_section(self, section, factor=1) -> str:
        content = f"\n{section.value}"

        for account_type, balance in self.balances[section.name].items():
            label = f"\n{self.indent}{account_type}"
            content += f"{label}{balance * factor:>{self.width - len(label) + 1}}"
        return content

    def _print_result(self, result, grandtotal=False, factor=1) -> str:
        return f"""{f"{self.subtotal:>{self.width}}"}\n{result}{f"{self.result_amounts[result.name] * factor:>{self.width - len(result)}}"}\n{f"{self.grandtotal:>{self.width}}" if grandtotal else ""}"""

    # pylint: disable=trailing-whitespace
    def _print_total(self, section, factor=1, grandtotal=False) -> str:
        label = f"Total {section.value}"
        return f"""{f"{self.subtotal:>{self.width}}"}\n{label}{f"{self.totals[section.name] * factor:>{self.width - len(label)}}"}\n{f"{self.grandtotal:>{self.width}}" if grandtotal else ""}"""
