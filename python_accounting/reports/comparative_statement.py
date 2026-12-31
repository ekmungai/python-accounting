# reports/comparative_statement.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Presents a report next to the same report for earlier periods.

"""
import calendar
import json
from datetime import datetime, timedelta

from dateutil.relativedelta import relativedelta

from python_accounting.config import config
from python_accounting.exceptions import MissingReportingPeriodError
from python_accounting.models import ReportingPeriod
from python_accounting.reports.financial_statement import (
    amount_text,
    refuse_mixed_currencies,
    report_header,
)
from python_accounting.utils.dates import get_dates


def _year_before(date: datetime) -> datetime:
    """The same day a year earlier, or the last of the month for the last of the month."""
    earlier = date - relativedelta(years=1)
    if date.day == calendar.monthrange(date.year, date.month)[1]:
        last = calendar.monthrange(earlier.year, earlier.month)[1]
        earlier = earlier.replace(day=last)
    return earlier


class ComparativeStatement:
    """
    A report with a column for each of the preceding periods (IAS 1.38, IFRS 18.31).

    An income statement, a cashflow statement and a statement of changes in equity are
    compared with the same period a year earlier, and a balance sheet or trial balance with
    the end of the preceding Reporting Periods (IAS 1.38 and IAS 34.20). A period from
    before the Entity's first Reporting Period is left out, so its first statements have one
    column.

    Every column is worked out from the Ledger now, with the Accounts as they are now. An
    Account that has moved to another Category or `statement_category` is therefore in its
    new place in every column, as IAS 1.41 and IFRS 18.33 ask for.

    Args:
        session (Session): The accounting session.
        report (type): The class of the report, for example BalanceSheet.
        start_date (`datetime`, optional): The start of the current period, for a report on
            a period. Defaults to the start of the Reporting Period.
        end_date (`datetime`, optional): The end of the current period. Defaults to today.
        comparatives (int): How many preceding periods to show. Defaults to 1.
        **options: Passed on to the report, for example `ifrs_18=True`.
    """

    reports: list
    """(list): The reports, the current period first."""
    layout: list
    """(list): The lines printed, in order: the kind and the label of each, and a list with
    an amount for each period."""

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        session,
        report: type,
        start_date: datetime = None,
        end_date: datetime = None,
        comparatives: int = 1,
        **options,
    ) -> None:
        self.session = session
        # Each report checks its own range against the Reporting Periods.
        _, end_date, _, _ = get_dates(
            session, start_date, end_date, single_period=False
        )
        self.reports = []
        for dates in self._periods(session, report, start_date, end_date, comparatives):
            self.reports.append(report(session, **dates, **options))
        self.title = self.reports[0].title
        self.currencies = set().union(*(item.currencies for item in self.reports))
        refuse_mixed_currencies(self.currencies)
        self.layout = self._merged_layout()

    @staticmethod
    def _periods(session, report, start_date, end_date, comparatives) -> list:
        """The dates of each column, as arguments of the report."""
        as_at = not report.is_for_a_period
        periods = [
            {"end_date": end_date}
            if as_at
            else {"start_date": start_date, "end_date": end_date}
        ]
        for _ in range(comparatives):
            if as_at:
                period = ReportingPeriod.get_period(session, end_date)
                end_date = period.interval()["start"] - timedelta(days=1)
            else:
                start_date = start_date and start_date - relativedelta(years=1)
                end_date = _year_before(end_date)
            try:
                ReportingPeriod.get_period(session, end_date)
            except MissingReportingPeriodError:
                break
            periods.append(
                {"end_date": end_date}
                if as_at
                else {"start_date": start_date, "end_date": end_date}
            )
        return periods

    def __repr__(self) -> str:
        ends = ", ".join(f"{item.end_date:%Y-%m-%d}" for item in self.reports)
        return f"{self.title}: {ends}"

    def _merged_layout(self) -> list:
        """The lines of all the reports, with an amount for each. A line that is only in
        one of them goes after the line it follows there."""
        order, amounts = [], []
        for item in self.reports:
            heading, position, values = None, 0, {}
            for kind, label, amount in item.layout:
                if kind == "heading":
                    heading = label
                key = (heading, kind, label)
                if key in order:
                    position = order.index(key) + 1
                else:
                    order.insert(position, key)
                    position += 1
                values[key] = amount
            amounts.append(values)
        return [
            (
                key[1],
                key[2],
                None
                if key[1] == "heading"
                else [values.get(key, 0) for values in amounts],
            )
            for key in order
        ]

    def __str__(self) -> str:
        if not self.layout:  # such as the statement of changes in equity
            return "\n".join(str(item) for item in self.reports)
        reports = config.reports
        indent = " " * reports["indent_length"]
        column = reports["result_length"] + 1
        labels = max(len(label) for _, label, _ in self.layout) + len(indent)
        width = labels + column * len(self.reports)

        def row(label, values) -> str:
            return f"{label:<{labels}}" + "".join(f"{value:>{column}}" for value in values)

        def underline(character) -> str:
            return row("", [character * reports["result_length"]] * len(self.reports))

        short = config.dates["short"]
        ends = [item.end_date.strftime(short) for item in self.reports]
        lines = [
            "",
            self.session.entity.name.center(width).rstrip(),
            self.title.center(width).rstrip(),
            "",
        ]
        if not self.reports[0].is_for_a_period:
            lines.append(row("As at", ends))
        else:
            lines.append(row("From", [item.start_date.strftime(short) for item in self.reports]))
            lines.append(row("To", ends))
        for kind, label, amounts in self.layout:
            if kind == "heading":
                lines += ["", label]
            elif kind == "line":
                lines.append(row(indent + label, amounts))
            else:
                lines += [underline("_"), row(label, amounts)]
                lines.append(underline("=") if kind == "grandtotal" else "")
        return "\n".join(lines) + "\n"

    def to_dict(self) -> dict:
        """
        The statement as plain data, ready for `json.dumps`. Amounts are strings, as in the
        reports.

        Returns:
            dict: The report, title, Entity and currency; the printed `lines`, each with
            its kind, label and an amount for each period; and under `periods` each report
            in full (see `FinancialStatement.to_dict`), the current period first.
        """
        return {
            "report": self.reports[0].config,
            "title": self.title,
            **report_header(self.session, self.currencies),
            "lines": [
                {
                    "kind": kind,
                    "label": label,
                    "amounts": amounts
                    and [
                        amount_text(self.session, self.currencies, amount)
                        for amount in amounts
                    ],
                }
                for kind, label, amounts in self.layout
            ],
            "periods": [item.to_dict() for item in self.reports],
        }

    def to_json(self, **kwargs) -> str:
        """
        The statement as JSON (see `to_dict`).

        Args:
            **kwargs: Passed on to `json.dumps`, e.g. `indent=2`.

        Returns:
            str: The JSON document.
        """
        return json.dumps(self.to_dict(), **kwargs)
