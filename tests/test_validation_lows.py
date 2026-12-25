# tests/test_validation_lows.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Small validation refusals: empty salt, cross-Entity category,
SQLite foreign keys, Currency and User values, non-finite and
boolean amounts. Each of these was accepted, or crashed with a raw
Python error, before.
"""

import asyncio
from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from python_accounting.config import config
from python_accounting.database.session import get_async_session, get_session
from python_accounting.exceptions import (
    InvalidAmountError,
    InvalidCategoryError,
    InvalidCurrencyError,
    InvalidDecimalPlacesError,
    InvalidUserError,
)
from python_accounting.models import (
    Account,
    Assignment,
    Balance,
    Base,
    Category,
    Currency,
    Entity,
    LineItem,
    Tax,
    ExchangeRate,
    Transaction,
    User,
)
from python_accounting.transactions import JournalEntry


@pytest.mark.parametrize("salt", ["", "   ", None, 123])
def test_empty_or_non_string_salt_refused(salt):
    """An empty, blank, None or non-string salt is refused, unchanged."""
    before = dict(config.hashing)
    with pytest.raises(ValueError):
        config.configure_hashing(salt=salt)
    assert config.hashing == before


def test_cross_entity_category_is_a_domain_error(session, entity, currency):
    """An Account in another Entity's Category raises a domain error,
    not AttributeError from a filtered-out lookup."""
    session.entity = None
    entity2 = Entity(name="Test Entity Two")
    session.add(entity2)
    session.flush()
    category2 = Category(
        name="Other Bank",
        category_account_type=Account.AccountType.BANK,
        entity_id=entity2.id,
    )
    session.add(category2)
    session.commit()

    session.entity = entity
    with pytest.raises(InvalidCategoryError):
        session.add(
            Account(
                name="Bank",
                account_type=Account.AccountType.BANK,
                currency_id=currency.id,
                category_id=category2.id,
                entity_id=entity.id,
            )
        )
        session.flush()
    session.rollback()


def test_missing_category_is_a_domain_error(session, entity, currency):
    """An Account naming a Category that does not exist likewise."""
    with pytest.raises(InvalidCategoryError):
        session.add(
            Account(
                name="Bank",
                account_type=Account.AccountType.BANK,
                currency_id=currency.id,
                category_id=999999,
                entity_id=entity.id,
            )
        )
        session.flush()
    session.rollback()


def test_sqlite_foreign_keys_are_on():
    """A session on SQLite enforces foreign keys: an orphan row is
    refused by the database instead of committing."""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with get_session(engine) as session:
        assert session.connection().execute(
            text("PRAGMA foreign_keys")
        ).scalar() == 1
        entity = Entity(name="FK Entity")
        session.add(entity)
        session.commit()
        with pytest.raises(IntegrityError):
            session.add(
                Account(
                    name="Orphan",
                    account_type=Account.AccountType.BANK,
                    currency_id=999999,
                    entity_id=entity.id,
                )
            )
            session.flush()
        session.rollback()


def test_async_sqlite_foreign_keys_are_on():
    """An async session on SQLite enforces foreign keys too: the
    pragma is set on checkout from the async engine's pool, so an
    orphan row is refused instead of committing."""
    pytest.importorskip("aiosqlite")
    pytest.importorskip("greenlet")
    from sqlalchemy.ext.asyncio import (  # pylint: disable=import-outside-toplevel
        create_async_engine,
    )
    from sqlalchemy.pool import StaticPool  # pylint: disable=import-outside-toplevel

    async def main():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        def orphan(session):
            assert session.connection().execute(
                text("PRAGMA foreign_keys")
            ).scalar() == 1
            entity = Entity(name="FK Async Entity")
            session.add(entity)
            session.flush()
            session.add(
                Account(
                    name="Orphan",
                    account_type=Account.AccountType.BANK,
                    currency_id=999999,
                    entity_id=entity.id,
                )
            )
            with pytest.raises(IntegrityError):
                session.flush()
            session.rollback()

        async with get_async_session(engine) as session:
            await session.run_sync(orphan)
        await engine.dispose()

    asyncio.run(main())


@pytest.mark.parametrize("code", ["usd", "US", "USDD", "U1D", "", None])
def test_malformed_currency_code_refused(session, entity, code):
    """A Currency code must be three capital letters."""
    with pytest.raises(InvalidCurrencyError):
        session.add(Currency(name="Dollars", code=code, entity_id=entity.id))
        session.flush()
    session.rollback()


def test_currency_decimal_places_still_validated(session, entity):
    """The code and name checks sit beside the decimal places check
    from #104 in one validate: a good code with bad decimal places
    is refused, and good decimal places save."""
    with pytest.raises(InvalidDecimalPlacesError):
        session.add(
            Currency(
                name="Euro", code="EUR", decimal_places=5, entity_id=entity.id
            )
        )
        session.flush()
    session.rollback()
    session.add(
        Currency(name="Euro", code="EUR", decimal_places=2, entity_id=entity.id)
    )
    session.commit()


def test_duplicate_currency_code_refused(session, entity, currency):
    """One Entity cannot hold two Currencies with the same code."""
    assert currency.code == "USD"
    with pytest.raises(InvalidCurrencyError):
        session.add(Currency(name="Dollars Again", code="USD", entity_id=entity.id))
        session.flush()
    session.rollback()


def test_the_code_of_a_destroyed_currency_can_be_used_again(session, entity):
    """A deleted Currency keeps its code, as it can be restored; a destroyed one cannot."""
    euro = Currency(name="Euro", code="EUR", entity_id=entity.id)
    session.add(euro)
    session.commit()
    session.delete(euro)
    session.commit()
    with pytest.raises(InvalidCurrencyError):
        session.add(Currency(name="Euro Again", code="EUR", entity_id=entity.id))
        session.flush()
    session.rollback()

    session.destroy(euro)
    session.commit()
    session.add(Currency(name="Euro Again", code="EUR", entity_id=entity.id))
    session.commit()


def test_same_currency_code_in_another_entity_allowed(session, entity, currency):
    """The duplicate check is per Entity: another Entity may use USD."""
    assert entity.id != currency.entity_id or currency.code == "USD"
    session.entity = None
    entity2 = Entity(name="Test Entity Two")
    session.add(entity2)
    session.flush()
    session.add(Currency(name="US Dollars", code="USD", entity_id=entity2.id))
    session.commit()


@pytest.mark.parametrize("email", ["not-an-email", "a@b", "", None, "a b@c.d"])
def test_malformed_user_email_refused(session, entity, email):
    """A User email must look like an email address."""
    with pytest.raises(InvalidUserError):
        session.add(User(name="Test User", email=email, entity_id=entity.id))
        session.flush()
    session.rollback()


def test_duplicate_user_email_refused(session, entity):
    """One Entity cannot hold two Users with the same email."""
    session.add(User(name="One", email="one@example.com", entity_id=entity.id))
    session.commit()
    with pytest.raises(InvalidUserError):
        session.add(User(name="Two", email="one@example.com", entity_id=entity.id))
        session.flush()
    session.rollback()


@pytest.mark.parametrize("email", ["One@Example.com", "ONE@EXAMPLE.COM"])
def test_user_emails_differing_in_capitals_are_duplicates(session, entity, email):
    """Whether the other User is saved already or new in the same flush."""
    session.add(User(name="One", email="one@example.com", entity_id=entity.id))
    with pytest.raises(InvalidUserError):
        session.add(User(name="Two", email=email, entity_id=entity.id))
        session.flush()
    session.rollback()

    session.add(User(name="One", email="one@example.com", entity_id=entity.id))
    session.commit()
    with pytest.raises(InvalidUserError):
        session.add(User(name="Two", email=email, entity_id=entity.id))
        session.flush()
    session.rollback()


def test_disposing_an_engine_does_not_add_the_foreign_key_listener_again(tmp_path):
    """A disposed engine's new pool has the listener of the old one."""
    engine = create_engine(f"sqlite:///{tmp_path}/disposed.db")
    for _ in range(3):
        get_session(engine).close()
        engine.dispose()
    get_session(engine).close()
    assert len(list(engine.pool.dispatch.checkout)) == 1
    with engine.connect() as connection:
        assert connection.execute(text("PRAGMA foreign_keys")).scalar() == 1
    engine.dispose()


def test_dropping_the_tables_of_a_sqlite_database_with_data(tmp_path):
    """As the README says to: with the enforcement off on the connection that drops."""
    engine = create_engine(f"sqlite:///{tmp_path}/dropped.db")
    Base.metadata.create_all(engine)
    with get_session(engine) as session:
        entity = Entity(name="Test Entity")
        session.add(entity)
        session.commit()
        currency = Currency(name="US Dollars", code="USD", entity_id=entity.id)
        session.add(currency)
        session.commit()
        entity.currency_id = currency.id
        session.commit()
    with engine.connect() as connection:
        assert connection.execute(text("PRAGMA foreign_keys")).scalar() == 1
        connection.execute(text("PRAGMA foreign_keys=OFF"))
        Base.metadata.drop_all(connection)
        connection.commit()
    with engine.connect() as connection:
        assert not connection.execute(
            text("SELECT name FROM sqlite_master WHERE type = 'table'")
        ).all()
    engine.dispose()


@pytest.mark.parametrize(
    "amount", [Decimal("Infinity"), Decimal("-Infinity"), Decimal("NaN"), True]
)
def test_non_finite_or_bool_line_item_amount_refused(
    session, entity, currency, amount
):
    """Infinity, NaN and True are not Line Item amounts."""
    account = Account(
        name="Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(account)
    session.flush()
    with pytest.raises(InvalidAmountError):
        session.add(
            LineItem(
                narration="Bad amount",
                account_id=account.id,
                amount=amount,
                entity_id=entity.id,
            )
        )
        session.flush()
    session.rollback()


def test_bool_quantity_and_tax_rate_refused(session, entity, currency):
    """A boolean quantity or Tax rate is refused the same way."""
    account = Account(
        name="Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(account)
    session.flush()
    with pytest.raises(InvalidAmountError):
        session.add(
            LineItem(
                narration="Bad quantity",
                account_id=account.id,
                amount=10,
                quantity=True,
                entity_id=entity.id,
            )
        )
        session.flush()
    session.rollback()

    with pytest.raises(InvalidAmountError):
        session.add(
            Tax(
                name="VAT",
                code="VAT",
                rate=Decimal("Infinity"),
                account_id=account.id,
                entity_id=entity.id,
            )
        )
        session.flush()
    session.rollback()


def test_non_finite_assignment_and_balance_amounts_refused(session, entity):
    """Assignment and Balance amounts refuse Infinity and booleans."""
    with pytest.raises(InvalidAmountError):
        session.add(
            Assignment(
                assignment_date=datetime.now(),
                transaction_id=1,
                assigned_id=2,
                assigned_type="ClientInvoice",
                assigned_no="INV1",
                amount=True,
                entity_id=entity.id,
            )
        )
        session.flush()
    session.rollback()

    with pytest.raises(InvalidAmountError):
        session.add(
            Balance(
                transaction_date=datetime.now(),
                transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
                amount=Decimal("Infinity"),
                balance_type=Balance.BalanceType.DEBIT,
                account_id=1,
                entity_id=entity.id,
            )
        )
        session.flush()
    session.rollback()


def test_non_finite_main_account_amount_refused(session, entity, currency):
    """A compound Journal Entry main amount refuses Infinity."""
    account = Account(
        name="Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(account)
    session.flush()
    with pytest.raises(InvalidAmountError):
        session.add(
            JournalEntry(
                narration="Bad compound",
                transaction_date=datetime.now(),
                account_id=account.id,
                compound=True,
                main_account_amount=Decimal("Infinity"),
                entity_id=entity.id,
            )
        )
        session.flush()
    session.rollback()


@pytest.mark.parametrize("rate", ["Infinity", "-Infinity", "NaN"])
def test_exchange_rate_string_non_finite_refused(session, entity, rate):
    """A string rate is converted with Decimal, so its non-finite
    forms are refused like the Decimal forms."""
    other = Currency(name="Euros", code="EUR", entity_id=entity.id)
    session.add(other)
    session.flush()
    with pytest.raises(InvalidAmountError):
        session.add(
            ExchangeRate(
                currency_id=other.id,
                rate=rate,
                valid_from=datetime(2026, 1, 1),
                entity_id=entity.id,
            )
        )
        session.flush()
    session.rollback()
