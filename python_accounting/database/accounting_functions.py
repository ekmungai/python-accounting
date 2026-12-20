# database/accounting_functions.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
This mixin providses accounting specific functionality to the standard sqlachemy session.
"""

# pylint: disable=too-few-public-methods
from datetime import datetime
from sqlalchemy import orm, select
from python_accounting.models import ReportingPeriod


class AccountingFunctionsMixin:
    """
    Accounting functions class.

    """

    def _year_period(self, year: int) -> orm.Mapped["ReportingPeriod"]:
        return self.scalars(
            select(ReportingPeriod)
            .where(ReportingPeriod.calendar_year == year)
            .where(ReportingPeriod.entity_id == self.entity.id)
            .execution_options(ignore_isolation=True)
        ).first()

    def _set_reporting_period(self) -> None:
        """Sets the current Reporting Period for the session Entity.

        This method flushes but does not commit; the caller owns the
        transaction and must commit when its unit of work is complete.
        It is reached from a session listener when an object is added,
        so committing here would commit the caller's unrelated
        pending work.
        """
        year = ReportingPeriod.date_year(datetime.today(), self.entity)
        existing = self._year_period(year)

        if existing:
            self.entity.reporting_period_id = existing.id
        elif self._year_period(year + 1):
            # Earlier versions opened this period before it began. Back-dating one
            # beside it would leave two open, so it is left for
            # python_accounting.utils.reporting_period_repair to resolve.
            return
        else:
            # transission the previous period to adjusting status if one exists
            previous_period = self._year_period(year - 1)
            if (
                previous_period
                and previous_period.status == ReportingPeriod.Status.OPEN
            ):
                previous_period.status = ReportingPeriod.Status.ADJUSTING
                self.add(previous_period)
                self.flush()

            past_periods = (
                self.query(ReportingPeriod)
                .filter(ReportingPeriod.entity_id == self.entity.id)
                .execution_options(ignore_isolation=True)
                .count()
            )

            self.add(
                ReportingPeriod(
                    calendar_year=year,
                    period_count=past_periods + 1,
                    entity_id=self.entity.id,
                )
            )
            self.flush()

            self.entity.reporting_period = self._year_period(year)
        self.flush()
