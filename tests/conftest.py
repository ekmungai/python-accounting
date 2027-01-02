# tests/conftest.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

import os
import sys
from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from python_accounting.models import (
    Account,
    Base,
    Currency,
    Entity,
    LineItem,
    Tax,
)
from python_accounting.transactions import CashPurchase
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
        return FixedDateTime

    return freeze


@pytest.fixture
def late_in_the_year(freeze_today, monkeypatch):
    """Fixes today at 30 December, in the tests as well as in the library.

    For tests that report on entries dated through the year, or that date
    entries some days ago: early in a year the first lie in the future and
    the second in a year with no Reporting Period.
    """
    fixed = freeze_today(datetime.now().year, 12, 30)
    for name, module in list(sys.modules.items()):
        if name.startswith("tests.test_") and getattr(module, "datetime", None) is datetime:
            monkeypatch.setattr(module, "datetime", fixed)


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
    # M9: bulk assignment no longer reads today (it stamps the receipt
    # date), so there is no assigning.datetime to freeze any more.
    return FixedDateTime.today()


@pytest.fixture
def tax_document(session, entity, currency):
    """Create persisted tax documents using the existing accounting session."""
    accounts = [
        Account(
            name=name,
            account_type=kind,
            currency_id=currency.id,
            entity_id=entity.id,
        )
        for name, kind in [
            ("Bank", Account.AccountType.BANK),
            ("Sales", Account.AccountType.OPERATING_REVENUE),
            ("Purchases", Account.AccountType.OPERATING_EXPENSE),
            ("Tax", Account.AccountType.CONTROL),
        ]
    ]
    session.add_all(accounts)
    session.flush()
    bank, sales, purchases, control = accounts

    def create(document_type, lines):
        document = document_type(
            narration="Tax summary test",
            transaction_date=datetime.now(),
            account_id=bank.id,
            entity_id=entity.id,
        )
        session.add(document)
        session.flush()
        taxes = {}
        for amount, quantity, inclusive, code, rate in lines:
            if code is not None and code not in taxes:
                tax = Tax(
                    name=code,
                    code=code,
                    rate=Decimal(rate),
                    account_id=control.id,
                    entity_id=entity.id,
                )
                session.add(tax)
                session.flush()
                taxes[code] = tax
            line = LineItem(
                narration="Tax summary line",
                account_id=(purchases if document_type is CashPurchase else sales).id,
                amount=Decimal(amount),
                quantity=Decimal(quantity),
                tax_inclusive=inclusive,
                tax_id=taxes[code].id if code is not None else None,
                entity_id=entity.id,
            )
            session.add(line)
            session.flush()
            document.line_items.add(line)
        session.flush()
        return document, control

    return create
