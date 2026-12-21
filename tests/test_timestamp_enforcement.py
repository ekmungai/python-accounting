# tests/test_timestamp_enforcement.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Timestamps are UTC, have a server default, and are refreshed on Core paths (H5, L1).

SQLite drops the timezone on storage, so a value read back from the
database is naive: the "UTC" property of a stored value is checked
by comparing its wall time against UTC now, while the
timezone-aware property is checked on the Python-side value before
the round trip.
"""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.dialects import mysql, postgresql, sqlite
from sqlalchemy.schema import CreateTable

from python_accounting.models import (
    Account,
    Balance,
    Entity,
    Recyclable,
    ReportingPeriod,
    Transaction,
    User,
)
from python_accounting.utils.reporting_period_repair import find, repair

YEAR = datetime.now().year
FROZEN = datetime(2020, 1, 1)


def _utc_wall_time_within(value, seconds=10):
    """A stored (naive) value is within `seconds` of UTC now."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    return abs((value - now).total_seconds()) < seconds


def _set_updated_at(session, row_id, value):
    session.connection().execute(
        update(Recyclable.__table__)
        .where(Recyclable.__table__.c.id == row_id)
        .values(updated_at=value)
    )
    session.commit()


def test_core_insert_omitting_timestamps_stores_non_null_utc(
    session, entity
):
    """A direct SQL insert that omits both timestamps gets the server default.

    The insert is raw textual SQL, not SQLAlchemy's `insert()`: the
    Python-side column default fires for `insert()` constructs, so
    only a raw insert proves the server default. Before this fix
    the raw insert failed the columns' NOT NULL constraint.
    """
    connection = session.connection()
    # The table name is quoted per dialect: double quotes are not
    # valid MySQL, which needs backticks, while PostgreSQL and SQLite
    # take double quotes. The insert stays raw textual SQL, not
    # SQLAlchemy's insert(), so only the raw insert proves the server
    # default.
    table_name = connection.dialect.identifier_preparer.quote("user")
    connection.execute(
        text(
            f"INSERT INTO {table_name} (name, email, entity_id) "
            "VALUES (:name, :email, :entity_id)"
        ),
        {
            "name": "Timestamp",
            "email": "ts@example.com",
            "entity_id": entity.id,
        },
    )
    session.commit()
    # The connection above is closed by the commit; re-acquire it.
    row = session.connection().execute(
        select(User.__table__.c.created_at, User.__table__.c.updated_at).where(
            User.__table__.c.email == "ts@example.com"
        )
    ).first()
    assert row.created_at is not None
    assert row.updated_at is not None
    assert _utc_wall_time_within(row.created_at)
    assert _utc_wall_time_within(row.updated_at)


def test_orm_timestamps_are_aware_utc(session, entity):
    """The Python-side defaults are timezone-aware UTC."""
    user = User(name="Aware", email="aware@example.com", entity_id=entity.id)
    session.add(user)
    session.flush()
    assert user.created_at.tzinfo is timezone.utc
    assert user.updated_at.tzinfo is timezone.utc
    session.commit()
    # SQLite drops the timezone on storage; the wall time stays UTC.
    session.expire(user)
    assert user.created_at.tzinfo is None
    assert _utc_wall_time_within(user.created_at)
    assert _utc_wall_time_within(user.updated_at)


def _set_session_time_zone(connection):
    """Put the database session in UTC+3, where the server has one."""
    if connection.dialect.name == "postgresql":
        connection.execute(text("SET TIME ZONE 'Africa/Nairobi'"))
    elif connection.dialect.name in ("mysql", "mariadb"):
        connection.execute(text("SET time_zone = '+03:00'"))


def test_orm_timestamps_stored_as_utc_in_non_utc_session(session, entity):
    """ORM timestamps keep their UTC wall time whatever the session's zone.

    psycopg2 sends an aware datetime as `timestamptz`, and PostgreSQL
    converts it to the session's time zone before storing it in a
    `timestamp without time zone` column. Before the fix, a session in
    UTC+3 stored ORM timestamps three hours ahead of UTC.
    """
    connection = session.connection()
    _set_session_time_zone(connection)
    user = User(name="Zoned", email="zoned@example.com", entity_id=entity.id)
    session.add(user)
    entity.deleted_at = datetime.now(timezone.utc)
    session.flush()

    users = User.__table__
    row = connection.execute(
        select(users.c.created_at, users.c.updated_at).where(users.c.id == user.id)
    ).one()
    assert _utc_wall_time_within(row.created_at)
    assert _utc_wall_time_within(row.updated_at)
    recyclable = Recyclable.__table__
    row = connection.execute(
        select(recyclable.c.updated_at, recyclable.c.deleted_at).where(
            recyclable.c.id == entity.id
        )
    ).one()
    assert _utc_wall_time_within(row.updated_at)
    assert _utc_wall_time_within(row.deleted_at)
    session.rollback()


def test_aware_non_utc_timestamp_stored_as_utc_wall_time(session, entity):
    """An aware value in another zone is stored as its UTC wall time.

    deleted_at, destroyed_at and restored_at have no validator, so a
    caller may set them in any zone. SQLite drops the offset, so
    before the fix 15:00+03:00 was stored as 15:00.
    """
    entity.deleted_at = datetime(2026, 1, 1, 15, tzinfo=timezone(timedelta(hours=3)))
    session.flush()
    table = Recyclable.__table__
    stored = session.connection().execute(
        select(table.c.deleted_at).where(table.c.id == entity.id)
    ).scalar_one()
    assert stored == datetime(2026, 1, 1, 12)
    session.rollback()


def test_explicit_naive_or_non_utc_timestamp_rejected():
    """An explicit timestamp at construction must be aware UTC."""
    with pytest.raises(ValueError, match="must be a timezone-aware UTC"):
        Entity(name="Naive", created_at=datetime.now())
    with pytest.raises(ValueError, match="must be a timezone-aware UTC"):
        Entity(
            name="Non-UTC",
            created_at=datetime.now(timezone(timedelta(hours=5))),
        )
    with pytest.raises(ValueError, match="must be a timezone-aware UTC"):
        Entity(name="Naive updated", updated_at=datetime.now())
    # Aware UTC is accepted.
    Entity(name="UTC", created_at=datetime.now(timezone.utc))


def test_server_default_compiles_to_utc_per_dialect():
    """The server default is a UTC expression on every dialect.

    PostgreSQL `now()` and MySQL `NOW()` give the database server's
    local time, so the server default is compiled per dialect instead
    of using `func.now()`. This test compiles the table DDL for each
    dialect and checks the UTC expression is the one emitted; the
    live MySQL and PostgreSQL DDL execution is not run here.
    """
    table = User.__table__
    sqlite_ddl = str(CreateTable(table).compile(dialect=sqlite.dialect()))
    assert "CURRENT_TIMESTAMP" in sqlite_ddl
    postgres_ddl = str(
        CreateTable(table).compile(dialect=postgresql.dialect())
    )
    assert "timezone('UTC', now())" in postgres_ddl
    mysql_ddl = str(CreateTable(table).compile(dialect=mysql.dialect()))
    assert "UTC_TIMESTAMP(6)" in mysql_ddl


def _account(session, entity, currency, account_type, name):
    account = Account(
        name=name,
        account_type=account_type,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(account)
    session.flush()
    return account


def _balance(session, entity, account, **attributes):
    balance = Balance(
        transaction_date=datetime(YEAR - 2, 12, 1),
        transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
        amount=50,
        balance_type=Balance.BalanceType.DEBIT,
        account_id=account.id,
        entity_id=entity.id,
        **attributes,
    )
    session.add(balance)
    session.commit()
    return balance


def _rollover(session, entity, freeze_today):
    """Roll the Entity over the way earlier versions did."""
    freeze_today(YEAR - 1, 8, 15)
    session.connection().execute(
        update(ReportingPeriod.__table__)
        .where(ReportingPeriod.__table__.c.id == entity.reporting_period_id)
        .values(calendar_year=YEAR - 1)
    )
    entity.year_start = 7
    session.commit()
    running = entity.reporting_period
    running.status = ReportingPeriod.Status.ADJUSTING
    session.commit()
    early = ReportingPeriod(
        calendar_year=YEAR,
        period_count=running.period_count + 1,
        entity_id=entity.id,
    )
    session.add(early)
    session.commit()
    entity.reporting_period_id = early.id
    session.commit()
    freeze_today(YEAR, 8, 15)
    return running, early


@pytest.mark.filterwarnings("ignore:Balances saved by versions up to 2.1.0")
def test_repair_write_refreshes_updated_at(
    session, entity, currency, freeze_today
):
    """A repair that moves a Balance and reopens a period refreshes both."""
    bank = _account(session, entity, currency, Account.AccountType.BANK, "Bank")
    running, early = _rollover(session, entity, freeze_today)
    balance = _balance(session, entity, bank)
    assert balance.reporting_period_id == early.id
    freeze_today(YEAR, 3, 15)
    _set_updated_at(session, balance.id, FROZEN)
    _set_updated_at(session, running.id, FROZEN)

    findings = find(session)
    assert len(findings.periods) == 1
    assert len(findings.balances) == 1
    assert repair(session, findings) == 2
    # Explicit commit: repair no longer commits the session.
    session.commit()

    session.expire_all()
    assert session.get(Balance, balance.id).updated_at > FROZEN
    assert _utc_wall_time_within(
        session.get(Balance, balance.id).updated_at
    )
    assert session.get(ReportingPeriod, running.id).updated_at > FROZEN
    assert session.get(ReportingPeriod, running.id).status == (
        ReportingPeriod.Status.OPEN
    )
