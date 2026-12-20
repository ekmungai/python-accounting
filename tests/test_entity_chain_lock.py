# tests/test_entity_chain_lock.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Sessions posting for the same Entity take turns under the entity hash chain (#52)."""

import threading
from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import event, select
from sqlalchemy.dialects import postgresql

from python_accounting.config import config
from python_accounting.database import event_listeners
from python_accounting.database.session import get_session
from python_accounting.models import Account, Balance, Currency, Entity, Ledger, LineItem
from python_accounting.transactions import CashSale, JournalEntry


@pytest.fixture
def accounts(session, entity, currency):
    """A bank and a revenue account."""
    bank = Account(
        name="Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    revenue = Account(
        name="Revenue",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([bank, revenue])
    session.commit()
    return bank, revenue


def _record(engine, listener) -> list:
    statements = []
    event.listen(engine, listener, lambda *args: statements.append(args))
    return statements


def test_posting_locks_the_entity_before_inserting_ledgers(
    monkeypatch, engine, session, accounts, post_document
):
    """With the entity chain, the Entity row is locked before any Ledger record is inserted."""
    monkeypatch.setitem(config.hashing, "chain", "entity")
    bank, revenue = accounts
    executed = _record(engine, "before_cursor_execute")
    post_document(JournalEntry, bank, revenue, datetime.now(), "100")
    session.commit()

    sql = [args[2].split()[:3] for args in executed]
    locks = [i for i, words in enumerate(sql) if words[:2] == ["UPDATE", "entity"]]
    inserts = [i for i, words in enumerate(sql) if words == ["INSERT", "INTO", "ledger"]]
    assert inserts and locks
    assert all(any(lock < insert for lock in locks) for insert in inserts)


def test_on_mysql_the_entity_is_locked_before_its_first_insert(
    monkeypatch, engine, session, accounts, post_document
):
    """On MySQL, the lock comes before the Transaction's insert, whose foreign key check would
    otherwise hold a shared lock on the Entity's row and deadlock with another poster."""
    monkeypatch.setitem(config.hashing, "chain", "entity")
    monkeypatch.setattr(event_listeners, "_locks_before_every_insert", lambda _: True)
    bank, revenue = accounts
    executed = _record(engine, "before_cursor_execute")
    post_document(JournalEntry, bank, revenue, datetime.now(), "100")
    session.commit()

    sql = [args[2].split()[:3] for args in executed]
    first_lock = next(i for i, words in enumerate(sql) if words[:2] == ["UPDATE", "entity"])
    first_insert = next(i for i, words in enumerate(sql) if words[:2] == ["INSERT", "INTO"])
    assert first_lock < first_insert


def test_on_other_databases_only_ledger_inserts_take_the_lock(
    monkeypatch, engine, session, accounts
):
    """Elsewhere, adding records other than Ledgers and new Transactions takes no lock."""
    monkeypatch.setitem(config.hashing, "chain", "entity")
    monkeypatch.setattr(event_listeners, "_locks_before_every_insert", lambda _: False)
    bank, _ = accounts
    executed = _record(engine, "before_cursor_execute")
    session.add(
        Account(
            name="Petty Cash",
            account_type=Account.AccountType.BANK,
            currency_id=bank.currency_id,
            entity_id=bank.entity_id,
        )
    )
    session.commit()
    assert not [args for args in executed if args[2].startswith("UPDATE entity")]


def test_legacy_chain_takes_no_lock(monkeypatch, engine, session, accounts):
    """The legacy chain posts a numbered Transaction without locking the Entity."""
    monkeypatch.setitem(config.hashing, "chain", "legacy")
    bank, revenue = accounts
    document = JournalEntry(
        narration="Numbered before posting",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=bank.entity_id,
    )
    line = LineItem(
        narration="Line", account_id=revenue.id, amount=Decimal("100"), entity_id=bank.entity_id
    )
    session.add_all([document, line])
    session.flush()
    document.line_items.add(line)
    session.commit()  # numbering locked the Entity until here
    executed = _record(engine, "before_cursor_execute")
    document.post(session)
    session.commit()
    assert not [args for args in executed if args[2].startswith("UPDATE entity")]


def test_hashing_reads_the_predecessor_with_a_locking_read(
    monkeypatch, engine, session, accounts, post_document
):
    """Storing a hash reads the predecessor with FOR SHARE; verifying it does not lock."""
    monkeypatch.setitem(config.hashing, "chain", "entity")
    bank, revenue = accounts
    executed = _record(engine, "before_execute")

    def predecessor_reads():
        compiled = [
            str(args[1].compile(dialect=postgresql.dialect()))
            for args in executed
            if hasattr(args[1], "compile")
        ]
        return [sql for sql in compiled if "ORDER BY ledger.id DESC" in sql]

    document = post_document(JournalEntry, bank, revenue, datetime.now(), "100")
    session.commit()
    reads = predecessor_reads()
    assert reads and all(sql.endswith("FOR SHARE") for sql in reads)

    executed.clear()
    assert document.is_secure(session)
    reads = predecessor_reads()
    assert reads and not any("FOR SHARE" in sql for sql in reads)


def _concurrent_setup(engine, name) -> tuple:
    """Commits an Entity with a currency, bank and revenue accounts, and an unposted Journal
    Entry, and returns their ids."""
    with get_session(engine) as setup:
        entity = Entity(name=name)
        setup.add(entity)
        setup.commit()
        currency = Currency(name="US Dollars", code="USD", entity_id=entity.id)
        setup.add(currency)
        setup.commit()
        bank = Account(
            name="Bank",
            account_type=Account.AccountType.BANK,
            currency_id=currency.id,
            entity_id=entity.id,
        )
        revenue = Account(
            name="Revenue",
            account_type=Account.AccountType.OPERATING_REVENUE,
            currency_id=currency.id,
            entity_id=entity.id,
        )
        setup.add_all([bank, revenue])
        setup.commit()
        document = JournalEntry(
            narration="Concurrent posting",
            transaction_date=datetime.now(),
            account_id=bank.id,
            entity_id=entity.id,
        )
        setup.add(document)
        setup.commit()
        return (entity.id, currency.id, bank.id, revenue.id, document.id)


def test_concurrent_posting_for_an_entity_is_serialised(monkeypatch, engine):
    """A second session posting for the same Entity waits, and both chains verify.

    SQLite allows one writer at a time, so the race needs PostgreSQL or MySQL: point
    config.toml's database url at one to run this test.
    """
    if engine.dialect.name == "sqlite":
        pytest.skip("SQLite allows one writer at a time; run against PostgreSQL or MySQL.")
    monkeypatch.setitem(config.hashing, "chain", "entity")

    ids = _concurrent_setup(engine, "Concurrent Posting")

    def ledger():
        entity_id, currency_id, bank_id, revenue_id, document_id = ids
        return Ledger(
            entity_id=entity_id,
            transaction_id=document_id,
            currency_id=currency_id,
            post_account_id=bank_id,
            folio_account_id=revenue_id,
            transaction_date=datetime.now(),
            entry_type=Balance.BalanceType.DEBIT,
            amount=Decimal("1"),
        )

    with get_session(engine) as first, get_session(engine) as second:
        first.entity = first.get(Entity, ids[0])
        second.entity = second.get(Entity, ids[0])
        first.add(ledger())
        first.flush()  # holds an uncommitted Ledger record of the Entity

        done, errors = threading.Event(), []

        def post_second():
            try:
                second.add(ledger())
                second.flush()
                second.commit()
            except Exception as error:  # pylint: disable=broad-except
                errors.append(error)
            finally:
                done.set()

        thread = threading.Thread(target=post_second)
        thread.start()
        waited = not done.wait(2)
        first.commit()
        thread.join(30)

        assert waited, "the second session posted while the first held the Entity's Ledgers"
        assert not errors, errors

    with get_session(engine) as check:
        check.entity = check.get(Entity, ids[0])
        connection = check.connection()
        ledgers = check.scalars(
            select(Ledger).where(Ledger.entity_id == ids[0]).order_by(Ledger.id)
        ).all()
        assert len(ledgers) == 2
        assert all(ledger.hash == ledger.get_hash(connection) for ledger in ledgers)


def test_concurrent_posting_as_in_the_readme(monkeypatch, engine):
    """Two sessions each record a Transaction and post it in one database transaction, as the
    README does. Neither fails, and both Transactions' Ledger records verify.

    On MySQL, the Transaction's insert takes a shared lock on the Entity's row; without taking
    the Entity's lock first, the two sessions deadlock when posting. Needs PostgreSQL or MySQL.
    """
    if engine.dialect.name == "sqlite":
        pytest.skip("SQLite allows one writer at a time; run against PostgreSQL or MySQL.")
    monkeypatch.setitem(config.hashing, "chain", "entity")
    entity_id, _, bank_id, revenue_id, _ = _concurrent_setup(engine, "README Posting")

    def record(session, kind):
        session.entity = session.get(Entity, entity_id)
        document = kind(
            narration="README posting",
            transaction_date=datetime.now(),
            account_id=bank_id,
            entity_id=entity_id,
        )
        line = LineItem(
            narration="README posting",
            account_id=revenue_id,
            amount=Decimal("1"),
            entity_id=entity_id,
        )
        session.add_all([document, line])
        session.flush()
        document.line_items.add(line)
        session.flush()
        return document

    errors, recorded = [], threading.Event()

    with get_session(engine) as first, get_session(engine) as second:
        document = record(first, JournalEntry)

        def post_second():
            try:
                other = record(second, CashSale)
                recorded.set()
                other.post(second)
                # Posting flushes only; the caller commits, releasing
                # the Entity lock for the other session.
                second.commit()
            except Exception as error:  # pylint: disable=broad-except
                errors.append(error)
                second.rollback()

        thread = threading.Thread(target=post_second)
        thread.start()
        recorded.wait(2)  # with the lock taken first, the second session waits instead
        try:
            document.post(first)
            first.commit()
        except Exception as error:  # pylint: disable=broad-except
            errors.append(error)
            first.rollback()
        thread.join(60)
        assert not thread.is_alive(), "the second session did not finish posting"
        assert not errors, errors

    with get_session(engine) as check:
        check.entity = check.get(Entity, entity_id)
        connection = check.connection()
        ledgers = check.scalars(
            select(Ledger).where(Ledger.entity_id == entity_id).order_by(Ledger.id)
        ).all()
        assert len(ledgers) == 4
        assert all(ledger.hash == ledger.get_hash(connection) for ledger in ledgers)
