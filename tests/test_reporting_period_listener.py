# tests/test_reporting_period_listener.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Moving the current Reporting Period does not commit the caller's work."""

from datetime import datetime

from sqlalchemy import select

from python_accounting.database.session import get_session
from python_accounting.models import Account, Currency, Entity, ReportingPeriod


def _years(session, entity) -> list:
    return [
        period.calendar_year
        for period in session.scalars(
            select(ReportingPeriod)
            .where(ReportingPeriod.entity_id == entity.id)
            .order_by(ReportingPeriod.calendar_year)
            .execution_options(ignore_isolation=True)
        ).all()
    ]


def test_rollback_undoes_a_new_reporting_period(session, entity, currency, freeze_today):
    """When the year changes, the new Reporting Period is part of the caller's unit of work."""
    year = datetime.today().year
    assert _years(session, entity) == [year]

    freeze_today(year + 1, 3, 1)
    session.add(
        Account(
            name="Bank",
            account_type=Account.AccountType.BANK,
            currency_id=currency.id,
            entity_id=entity.id,
        )
    )
    assert _years(session, entity) == [year, year + 1]

    session.rollback()

    assert _years(session, entity) == [year]
    assert session.scalars(select(Account)).all() == []


def test_work_before_the_new_period_is_not_committed(session, entity, freeze_today):
    """Changes made before the period moved are not committed by the listener."""
    year = datetime.today().year
    session.add(Currency(name="Euro", code="EUR", entity_id=entity.id))
    session.flush()

    freeze_today(year + 1, 3, 1)
    session.add(Currency(name="Pound", code="GBP", entity_id=entity.id))
    session.rollback()

    codes = session.scalars(
        select(Currency.code).execution_options(ignore_isolation=True)
    ).all()
    assert "EUR" not in codes and "GBP" not in codes


def test_session_recovers_after_rolling_back_a_new_entity(engine):
    """A rolled back Entity does not stay the session's Entity."""
    with get_session(engine) as session:
        session.add(Entity(name="First"))
        session.rollback()

        second = Entity(name="Second")
        session.add(second)
        session.commit()
        session.add(Currency(name="US Dollars", code="USD", entity_id=second.id))
        session.commit()

        assert session.entity.id == second.id
        names = session.scalars(
            select(Entity.name).execution_options(ignore_isolation=True)
        ).all()
        assert names == ["Second"]
        assert _years(session, second) == [datetime.today().year]
