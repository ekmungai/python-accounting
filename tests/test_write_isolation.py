# tests/test_write_isolation.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Write-side Entity isolation: a session bound to one Entity must not
write into another Entity's books. Reads were already confined; add,
edit, delete, restore, destroy and erase were not.
"""

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from python_accounting.exceptions import CrossEntityWriteError
from python_accounting.models import Account, Currency, Entity


def _two_entities(session, entity, currency):
    """An account for the fixture Entity and one for a second Entity.

    Returns (entity2, account1, account2, currency2) with the session
    bound back to the first Entity.
    """
    account1 = Account(
        name="Bank One",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(account1)
    session.commit()

    session.entity = None
    entity2 = Entity(name="Test Entity Two")
    session.add(entity2)
    session.flush()
    currency2 = Currency(name="Euros", code="EUR", entity_id=entity2.id)
    session.add(currency2)
    session.flush()
    account2 = Account(
        name="Bank Two",
        account_type=Account.AccountType.BANK,
        currency_id=currency2.id,
        entity_id=entity2.id,
    )
    session.add(account2)
    session.commit()

    session.entity = entity
    return entity2, account1, account2, currency2


def test_add_cross_entity_refused(session, entity, currency):
    """Adding a record for another Entity raises and writes nothing."""
    entity2, _, _, currency2 = _two_entities(session, entity, currency)

    with pytest.raises(CrossEntityWriteError):
        session.add(
            Account(
                name="Intruder",
                account_type=Account.AccountType.BANK,
                currency_id=currency2.id,
                entity_id=entity2.id,
            )
        )
        session.flush()
    session.rollback()

    session.entity = entity2
    names = [a.name for a in session.scalars(select(Account)).all()]
    assert names == ["Bank Two"]


def test_edit_cross_entity_refused(session, entity, currency):
    """Editing another Entity's record and flushing raises."""
    _, _, account2, _ = _two_entities(session, entity, currency)

    account2.name = "Renamed"
    with pytest.raises(CrossEntityWriteError):
        session.flush()
    session.rollback()


def test_delete_cross_entity_refused(session, entity, currency):
    """Soft-deleting another Entity's record raises."""
    entity2, _, account2, _ = _two_entities(session, entity, currency)

    with pytest.raises(CrossEntityWriteError):
        session.delete(account2)
    session.rollback()

    session.entity = entity2
    assert session.get(Account, account2.id) is not None


def test_restore_cross_entity_refused(session, entity, currency):
    """Restoring another Entity's deleted record raises."""
    entity2, _, account2, _ = _two_entities(session, entity, currency)

    session.entity = entity2
    session.delete(account2)
    session.commit()
    deleted = session.get(Account, account2.id, include_deleted=True)

    session.entity = entity
    with pytest.raises(CrossEntityWriteError):
        session.restore(deleted)
    session.rollback()


def test_destroy_cross_entity_refused(session, entity, currency):
    """Destroying another Entity's record raises."""
    entity2, _, account2, _ = _two_entities(session, entity, currency)

    with pytest.raises(CrossEntityWriteError):
        session.destroy(account2)
    session.rollback()

    session.entity = entity2
    assert session.get(Account, account2.id) is not None


def test_erase_cross_entity_refused(session, entity, currency):
    """Erasing another Entity's record raises."""
    entity2, _, _, currency2 = _two_entities(session, entity, currency)

    with pytest.raises(CrossEntityWriteError):
        session.erase(currency2)
    session.rollback()

    session.entity = entity2
    assert session.get(Currency, currency2.id) is not None


def test_delete_other_entity_refused(session, entity, currency):
    """Deleting a different Entity itself raises."""
    entity2, _, _, _ = _two_entities(session, entity, currency)

    with pytest.raises(CrossEntityWriteError):
        session.delete(entity2)
    session.rollback()


def test_ignore_isolation_allows_cross_entity_write(session, entity, currency):
    """The explicit ignore_isolation escape hatch still writes across."""
    entity2, _, _, currency2 = _two_entities(session, entity, currency)

    session.info["ignore_isolation"] = True
    session.add(
        Account(
            name="Admin Added",
            account_type=Account.AccountType.BANK,
            currency_id=currency2.id,
            entity_id=entity2.id,
        )
    )
    session.commit()

    session.info["ignore_isolation"] = False
    session.entity = entity2
    names = sorted(a.name for a in session.scalars(select(Account)).all())
    assert names == ["Admin Added", "Bank Two"]


def test_stealing_record_by_entity_id_refused(session, entity, currency):
    """Reassigning another Entity's record into the session Entity raises."""
    _, _, account2, _ = _two_entities(session, entity, currency)

    account2.entity_id = entity.id
    with pytest.raises(CrossEntityWriteError):
        session.flush()
    session.rollback()


def test_stealing_a_loaded_record_by_entity_id_refused(session, entity, currency):
    """The stored entity_id comes from the attribute's history when it was loaded."""
    _, _, account2, _ = _two_entities(session, entity, currency)

    session.info["ignore_isolation"] = True
    session.refresh(account2)
    session.info["ignore_isolation"] = False
    assert account2.entity_id != entity.id
    account2.entity_id = entity.id
    with pytest.raises(CrossEntityWriteError):
        session.flush()
    session.rollback()


def test_edits_read_no_stored_entity_id(engine, session, entity, currency):
    """Editing records without moving them adds no query to the flush: the stored
    entity_id is only read when it was changed."""
    accounts = [
        Account(
            name=f"Bank {index}",
            account_type=Account.AccountType.BANK,
            currency_id=currency.id,
            entity_id=entity.id,
        )
        for index in range(5)
    ]
    session.add_all(accounts)
    session.commit()
    for account in accounts:
        assert account.name  # loaded before counting
    statements = []

    def count(_conn, _cursor, statement, *_):
        statements.append(statement.split()[0].upper())

    event.listen(engine, "before_cursor_execute", count)
    try:
        with session.no_autoflush:
            for account in accounts:
                account.name += " renamed"
        session.flush()
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert "SELECT" not in statements
    session.commit()


def test_unbound_session_edit_refused(session, entity, currency):
    """Editing an existing record with no session Entity raises."""
    _, account1, _, _ = _two_entities(session, entity, currency)

    session.entity = None
    account1.name = "Renamed"
    with pytest.raises(CrossEntityWriteError, match=r"get_session\(engine, entity_id"):
        session.flush()
    session.rollback()


def test_hard_delete_cross_entity_refused(session, entity, currency):
    """A hard delete reaching the deleted set is checked at flush."""
    _, _, account2, _ = _two_entities(session, entity, currency)

    Session.delete(session, account2)
    with pytest.raises(CrossEntityWriteError):
        session.flush()
    session.rollback()
