import os
from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from python_accounting.models import Entity, Base, Currency, LineItem
from python_accounting.database.session import get_session
from python_accounting.config import config


@pytest.fixture
def freeze_today(monkeypatch):
    """Returns a function that fixes the date the library takes to be today."""

    def freeze(year, month, day):
        class FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(year, month, day, 12, tzinfo=tz)

            @classmethod
            def today(cls):
                return cls.now()

        for module in (
            "python_accounting.database.accounting_functions",
            "python_accounting.database.event_listeners",
            "python_accounting.models.reporting_period",
            "python_accounting.utils.dates",
        ):
            monkeypatch.setattr(f"{module}.datetime", FixedDateTime)

    return freeze


def _assert_safe_to_drop(url) -> bool:
    """Whether the fixture may drop tables in this database.

    Returns False for an in-memory SQLite database, which is already
    empty and needs no drop. Refuses, by raising, to drop tables in
    any other database whose name contains neither "test" nor
    "scratch", so pointing the suite at an application's own
    database cannot destroy its tables.
    """
    parsed = make_url(url)
    if parsed.get_dialect().name == "sqlite" and parsed.database in (
        None,
        "",
        ":memory:",
    ):
        return False
    database_name = parsed.database or ""
    if "test" not in database_name.lower() and "scratch" not in (
        database_name.lower()
    ):
        raise RuntimeError(
            f"Refusing to drop tables in database {database_name!r}: "
            "the test fixture drops and recreates its tables, so it "
            "only runs against a database whose name contains 'test' "
            "or 'scratch'. Point PYTHON_ACCOUNTING_TEST_DATABASE_URL "
            "(or the url in config.toml) at such a database."
        )
    return True


@pytest.fixture
def engine():
    # PYTHON_ACCOUNTING_TEST_DATABASE_URL in the environment overrides
    # the configured URL, so the same suite can run against a live
    # MySQL or Postgres database. The name is library-specific on
    # purpose: many applications set DATABASE_URL for their own
    # database, and this fixture drops its tables, so it must never
    # pick that variable up. Without the override, the suite runs
    # against the configured default, an in-memory SQLite database.
    # The URL must point at a test or scratch database (see
    # _assert_safe_to_drop): when it is a persistent database, the
    # tables are dropped and recreated for every test, matching the
    # fresh-database-per-test behaviour the in-memory SQLite default
    # gives. The drop is keyed on the URL itself, not on how it was
    # set, so a live run may set it in config.toml instead.
    database = config.database
    url = os.environ.get("PYTHON_ACCOUNTING_TEST_DATABASE_URL") or database["url"]
    engine = create_engine(url, echo=database["echo"])
    if _assert_safe_to_drop(url):
        Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    return engine


@pytest.fixture
def session(engine):
    with get_session(engine) as session:
        yield session


@pytest.fixture
def entity(session):
    entity = Entity(name="Test Entity")
    session.add(entity)
    session.commit()
    return session.get(Entity, entity.id)


@pytest.fixture
def currency(session, entity):
    currency = Currency(name="US Dollars", code="USD", entity_id=entity.id)
    session.add(currency)
    session.commit()
    return session.get(Currency, currency.id)


@pytest.fixture
def post_document(session):
    """Returns a function that posts a single line document to the given account."""

    def post(document_type, account, line_account, date, amount):
        document = document_type(
            narration="Test document",
            transaction_date=date,
            account_id=account.id,
            entity_id=account.entity_id,
        )
        session.add(document)
        session.flush()
        line = LineItem(
            narration="Test line",
            account_id=line_account.id,
            amount=Decimal(amount),
            entity_id=account.entity_id,
        )
        session.add(line)
        session.flush()
        document.line_items.add(line)
        session.flush()
        document.post(session)
        # Explicit commit: posting no longer commits the session, and
        # the callers of this fixture read the posted state (ledgers,
        # is_posted) right after posting.
        session.commit()
        return document

    return post


@pytest.fixture
def fixed_today(monkeypatch):
    """Freezes today to midday on 31 January of the current year for reports and bulk assignment."""
    year = datetime.now().year

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(year, 1, 31, 12, tzinfo=tz)

        @classmethod
        def today(cls):
            return cls.now()

    monkeypatch.setattr("python_accounting.utils.dates.datetime", FixedDateTime)
    monkeypatch.setattr("python_accounting.mixins.assigning.datetime", FixedDateTime)
    return FixedDateTime.today()
