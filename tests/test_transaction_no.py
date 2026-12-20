# tests/test_transaction_no.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Transaction numbers are unique per Entity, even when two sessions record at once (#58)."""

import threading
from datetime import datetime

import pytest
from sqlalchemy import event
from sqlalchemy.dialects import postgresql

from python_accounting.database.session import get_session
from python_accounting.models import Account, Currency, Entity
from python_accounting.transactions import JournalEntry


@pytest.fixture
def bank(session, entity, currency):
    """A bank account."""
    account = Account(
        name="Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(account)
    session.commit()
    return account


def _journal(account, transaction_no=None) -> JournalEntry:
    return JournalEntry(
        narration="Numbered",
        transaction_date=datetime.now(),
        account_id=account.id,
        entity_id=account.entity_id,
        transaction_no=transaction_no,
    )


def test_numbers_follow_the_highest_in_use(session, bank):
    """A number given by hand doesn't make the next automatic number clash with it."""
    first = _journal(bank)
    session.add(first)
    session.commit()
    assert first.transaction_no == "JN01/0001"

    session.add(_journal(bank, "JN01/0003"))
    session.commit()

    third = _journal(bank)
    session.add(third)
    session.commit()
    assert third.transaction_no == "JN01/0004"


def test_numbers_ignore_other_prefixes(session, bank):
    """Numbers with another prefix, or a suffix that isn't a number, don't count."""
    session.add_all([_journal(bank, "JN01/0007-A"), _journal(bank, "IMPORTED-0099")])
    session.commit()
    document = _journal(bank)
    session.add(document)
    session.commit()
    assert document.transaction_no == "JN01/0001"


def test_numbering_locks_the_entity_first(engine, session, bank):
    """The Entity is locked before the highest number is read, whatever the hash chain."""
    statements = []
    event.listen(engine, "before_cursor_execute", lambda *args: statements.append(args[2]))
    session.add(_journal(bank))
    session.commit()

    words = [statement.split()[:2] for statement in statements]
    lock = words.index(["UPDATE", "entity"])
    read = next(i for i, statement in enumerate(statements) if "transaction_no LIKE" in statement)
    insert = words.index(["INSERT", "INTO"])
    assert lock < read and lock < insert


def test_numbering_reads_with_a_locking_read(engine, session, bank):
    """The highest number is read with FOR SHARE, so MySQL's snapshot can't hide one."""
    compiled = []

    def capture(_conn, clauseelement, *_):
        if hasattr(clauseelement, "compile"):
            compiled.append(str(clauseelement.compile(dialect=postgresql.dialect())))

    event.listen(engine, "before_execute", capture)
    session.add(_journal(bank))
    session.commit()
    reads = [sql for sql in compiled if "transaction_no LIKE" in sql]
    assert reads and all(sql.endswith("FOR SHARE") for sql in reads)


def test_concurrent_numbering_for_an_entity(engine):
    """Two sessions recording a Journal Entry for one Entity get different numbers.

    SQLite allows one writer at a time, so this needs PostgreSQL or MySQL.
    """
    if engine.dialect.name == "sqlite":
        pytest.skip("SQLite allows one writer at a time; run against PostgreSQL or MySQL.")

    with get_session(engine) as setup:
        entity = Entity(name="Concurrent Numbering")
        setup.add(entity)
        setup.commit()
        currency = Currency(name="US Dollars", code="USD", entity_id=entity.id)
        setup.add(currency)
        setup.commit()
        account = Account(
            name="Bank",
            account_type=Account.AccountType.BANK,
            currency_id=currency.id,
            entity_id=entity.id,
        )
        setup.add(account)
        setup.commit()
        entity_id, account_id = entity.id, account.id

    def record(session):
        session.entity = session.get(Entity, entity_id)
        document = JournalEntry(
            narration="Concurrent",
            transaction_date=datetime.now(),
            account_id=account_id,
            entity_id=entity_id,
        )
        session.add(document)
        session.flush()
        return document

    errors, numbers, done = [], [], threading.Event()
    with get_session(engine) as first, get_session(engine) as second:
        numbers.append(record(first).transaction_no)  # numbered, not committed

        def record_second():
            try:
                numbers.append(record(second).transaction_no)
                second.commit()
            except Exception as error:  # pylint: disable=broad-except
                errors.append(error)
                second.rollback()
            finally:
                done.set()

        thread = threading.Thread(target=record_second)
        thread.start()
        waited = not done.wait(2)
        first.commit()
        thread.join(30)

        assert not errors, errors
        assert waited, "the second session numbered while the first held the Entity"
        assert sorted(numbers) == ["JN01/0001", "JN01/0002"]
