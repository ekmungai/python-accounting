# tests/test_who_did_what.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""The session's User is recorded with what the session does."""

from datetime import datetime

import pytest
from sqlalchemy import select

from python_accounting.database.session import get_session
from python_accounting.exceptions import SessionUserEntityError, UnsavedUserError
from python_accounting.models import Entity, ReportingPeriod, User
from python_accounting.transactions import CashSale


@pytest.fixture
def users(session, entity):
    """Two saved Users."""
    records = [
        User(name=name, email=f"{name}@example.com", entity_id=entity.id)
        for name in ("clerk", "manager")
    ]
    session.add_all(records)
    session.commit()
    return records


@pytest.fixture
def lines():
    """One line of 100."""
    return [("100", "1", False, None, None)]


def test_recording_posting_and_reversing(session, users, tax_document, lines):
    """One User records the sale, another posts and reverses it."""
    clerk, manager = users
    session.user = clerk
    sale, _ = tax_document(CashSale, lines)
    session.commit()
    assert (sale.created_by, sale.posted_by) == (clerk, None)

    session.user = manager
    sale.post(session)
    reversal = sale.reverse(session, datetime.now())
    session.commit()
    assert (sale.created_by, sale.posted_by) == (clerk, manager)
    assert (reversal.created_by, reversal.posted_by) == (manager, manager)


def test_the_record_follows_the_session(session, users, tax_document, lines):
    """A User set on the Transaction itself is not taken over."""
    clerk, manager = users
    session.user = clerk
    sale, _ = tax_document(CashSale, lines)
    sale.created_by_id = manager.id
    session.commit()
    assert sale.created_by_id == clerk.id


def test_deleting_and_closing(session, entity, users, tax_document, lines):
    """The User is kept with the deletion and the change of status."""
    _, manager = users
    session.user = manager
    sale, _ = tax_document(CashSale, lines)
    session.delete(sale)
    entity.reporting_period.change_status(session, ReportingPeriod.Status.CLOSED)
    session.commit()
    assert sale.history[-1].recycled_by == manager
    assert entity.reporting_period.status_changes(session)[0].changed_by == manager


def test_without_a_user(session, tax_document, lines):
    """Nothing is recorded, as before."""
    sale, _ = tax_document(CashSale, lines)
    sale.post(session)
    session.commit()
    assert sale.created_by is None and sale.posted_by is None


def test_an_unsaved_user_is_refused(session, entity, tax_document, lines):
    """It has no id to record."""
    session.user = User(name="new", email="new@example.com", entity_id=entity.id)
    with pytest.raises(UnsavedUserError):
        tax_document(CashSale, lines)


def test_the_record_cannot_be_set_through_the_relationships(
    session, users, tax_document, lines
):
    """Nor a draft be given a User who posted it."""
    clerk, manager = users
    session.user = clerk
    sale, _ = tax_document(CashSale, lines)
    sale.created_by = manager
    sale.posted_by = manager
    session.commit()
    assert (sale.created_by, sale.posted_by) == (clerk, None)

    sale.posted_by_id = manager.id
    session.commit()
    assert sale.posted_by is None

    sale.posted_by = manager
    sale.post(session)
    session.commit()
    assert (sale.created_by, sale.posted_by) == (clerk, clerk)


def test_a_user_loaded_by_another_session(
    engine, session, entity, users, tax_document, lines
):
    """As the one signed in usually is: its id is recorded without loading it again."""
    assert users
    with get_session(engine, entity_id=entity.id) as other:
        clerk = other.scalar(select(User).where(User.name == "clerk"))
        clerk_id = clerk.id
        other.commit()  # expires it; leaving the block detaches it

    session.user = clerk
    sale, _ = tax_document(CashSale, lines)
    sale.post(session)
    session.commit()
    assert (sale.created_by_id, sale.posted_by_id) == (clerk_id, clerk_id)


def test_a_user_of_another_entity_is_refused(
    session, entity, users, tax_document, lines
):
    """Unless the session is one for cross-Entity administration."""
    assert users
    other = Entity(name="Other Entity")
    session.add(other)
    session.commit()
    session.entity = other
    stranger = User(name="stranger", email="stranger@example.com", entity_id=other.id)
    session.add(stranger)
    session.commit()
    session.entity = session.get(Entity, entity.id)

    session.user = stranger
    with pytest.raises(SessionUserEntityError):
        tax_document(CashSale, lines)
    session.rollback()

    session.info["ignore_isolation"] = True
    try:
        sale, _ = tax_document(CashSale, lines)
        session.commit()
        assert sale.created_by_id == stranger.id
    finally:
        session.info["ignore_isolation"] = False


def test_restoring_and_destroying(session, users, tax_document, lines):
    """Each keeps its User with the deletion it follows."""
    clerk, manager = users
    session.user = clerk
    sale, _ = tax_document(CashSale, lines)
    session.delete(sale)
    session.commit()

    session.user = manager
    session.restore(sale)
    session.commit()
    (deletion,) = sale.history
    assert (deletion.recycled_by, deletion.restored_by) == (clerk, manager)
    assert deletion.destroyed_by is None

    session.delete(sale)
    session.user = clerk
    session.destroy(sale)
    session.commit()
    assert len(sale.history) == 2
    assert (sale.history[-1].recycled_by, sale.history[-1].destroyed_by) == (manager, clerk)


def test_destroying_without_deleting_first(session, users, tax_document, lines):
    """The User is kept on a row of its own; without a User there is none, as before."""
    session.user = users[1]
    sale, _ = tax_document(CashSale, lines)
    session.destroy(sale)
    session.commit()
    (row,) = sale.history
    assert (row.recycled_by, row.destroyed_by) == (None, users[1])

    session.user = None
    other, _ = tax_document(CashSale, lines)
    session.destroy(other)
    session.commit()
    assert not other.history
