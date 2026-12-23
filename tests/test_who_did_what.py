# tests/test_who_did_what.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""The session's User is recorded with what the session does."""

from datetime import datetime

import pytest

from python_accounting.exceptions import UnsavedUserError
from python_accounting.models import ReportingPeriod, User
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
