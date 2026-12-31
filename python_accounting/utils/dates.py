# utils/dates.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Provides accounting specific date utilities.

"""
from datetime import datetime
from python_accounting.exceptions import (
    InvalidReportDateError,
    MissingReportingPeriodError,
)
from python_accounting.models.reporting_period import ReportingPeriod


def _check_single_period(session, start_date, period) -> None:
    try:
        start_period = ReportingPeriod.get_period(session, start_date)
    except MissingReportingPeriodError:
        # Only the end date has to be within a Reporting Period:
        # a start before the first period is a movement range
        # with nothing before it, and stays allowed.
        return
    if start_period.id != period.id:
        raise InvalidReportDateError(
            "the start and end dates are in different Reporting "
            "Periods. Figures with opening balances cover one "
            "Reporting Period at a time."
        )


def get_dates(
    session,
    start_date: datetime = None,
    end_date: datetime = None,
    single_period: bool = True,
) -> tuple:
    """
    Returns the dates of a report given the inputs provided.

    Args:
        session (Session): The accounting session of the report.
        start_date (`datetime`, optional): The start date. Defaults to the start of
            the Reporting Period containing the end date.
        end_date (`datetime`, optional): The end date. Defaults to today.
        single_period (bool): Whether the start date must be in the end date's
            Reporting Period. True for figures that include opening balances,
            which come from the end date's period. False for movements alone,
            which add up correctly over any range. Defaults to True.

    Raises:
        MissingReportingPeriodError: If no Reporting Period contains
            the end date.
        InvalidReportDateError: If the end date is before the start
            date, or, with `single_period`, the range spans two
            Reporting Periods. Opening balances are taken from the end
            date's period, so a range starting in an earlier one would
            add them to that earlier period's Transactions.

    Returns:
        tuple: The start date, the end of the end date, the start of its Reporting
        Period and the id of that Reporting Period.
    """
    end_date = datetime.today() if not end_date else end_date
    period = ReportingPeriod.get_period(session, end_date)
    period_start = period.interval()["start"]
    if start_date:
        # By calendar day, as the end date is taken to the end of
        # its day below: a start later that same day is in range.
        if end_date.date() < start_date.date():
            raise InvalidReportDateError(
                f"the end date {end_date:%Y-%m-%d} is before the "
                f"start date {start_date:%Y-%m-%d}."
            )
        if single_period:
            _check_single_period(session, start_date, period)
    start_date = period_start if not start_date else start_date

    return (
        start_date,
        end_date.replace(hour=23, minute=59, second=59, microsecond=999999),
        period_start,
        period.id,
    )
