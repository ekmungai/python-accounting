# tests/test_period_status_changes.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Closing and reopening a Reporting Period leaves a permanent record."""

import pytest
from sqlalchemy import select

from python_accounting.exceptions import PermanentRecordError
from python_accounting.models import PeriodStatusChange, ReportingPeriod

Status = ReportingPeriod.Status


def _changes(session, period) -> list:
    return [
        (change.from_status, change.to_status, change.reason)
        for change in period.status_changes(session)
    ]


def test_closing_and_reopening_are_recorded(session, entity):
    """With the reason, when one is given."""
    period = entity.reporting_period
    assert not _changes(session, period)

    period.change_status(session, Status.CLOSED)
    session.commit()
    period.change_status(session, Status.ADJUSTING, "Audit adjustments")
    session.commit()
    period.status = Status.CLOSED
    session.commit()

    assert _changes(session, period) == [
        (Status.OPEN, Status.CLOSED, None),
        (Status.CLOSED, Status.ADJUSTING, "Audit adjustments"),
        (Status.ADJUSTING, Status.CLOSED, None),
    ]
    change = period.status_changes(session)[1]
    assert change.created_at is not None
    assert change.entity_id == entity.id
    assert str(change) == f"{period}: CLOSED to ADJUSTING"


def test_only_changes_that_are_saved_are_recorded(session, entity):
    """Not the same status again, another field, nor a change rolled back."""
    period = entity.reporting_period
    period.status = Status.OPEN
    session.commit()
    period.period_count = 5
    session.commit()
    period.status = Status.CLOSED
    session.flush()
    session.rollback()

    assert period.status == Status.OPEN
    assert not _changes(session, period)


def test_the_record_is_permanent(session, entity):
    """It can be neither changed, deleted nor destroyed through the session."""
    entity.reporting_period.change_status(session, Status.CLOSED, "Year end")
    session.commit()
    change = session.scalars(select(PeriodStatusChange)).one()

    with pytest.raises(PermanentRecordError):
        session.delete(change)
    with pytest.raises(PermanentRecordError):
        session.destroy(change)
    change.reason = "Something else"
    with pytest.raises(PermanentRecordError):
        session.commit()
