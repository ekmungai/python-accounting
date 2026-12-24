# tests/test_session_entity.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""A session can start with a query or a report once it knows its Entity."""

import pytest
from sqlalchemy import select

from python_accounting.database.session import get_session
from python_accounting.exceptions import MissingEntityError, MissingSessionEntityError
from python_accounting.models import Account, Currency, Entity
from python_accounting.reports import IncomeStatement


def test_a_session_opened_for_an_entity_can_start_with_a_query(engine, currency):
    """The first query only sees the records of the Entity the session is for."""
    entity_id = currency.entity_id
    with get_session(engine) as session:
        other = Entity(name="Other")
        session.add(other)
        session.flush()
        session.add(Currency(name="Euro", code="EUR", entity_id=other.id))
        session.commit()
        other_id = other.id

    with get_session(engine, entity_id=entity_id) as session:
        assert session.scalars(select(Currency.code)).all() == ["USD"]
    with get_session(engine, entity_id=other_id) as session:
        assert session.scalars(select(Currency.code)).all() == ["EUR"]


def test_a_session_opened_for_an_entity_can_start_with_a_report(engine, currency):
    """A report can be the first thing a session does."""
    with get_session(engine, entity_id=currency.entity_id) as session:
        assert IncomeStatement(session).result_amounts["NET_PROFIT"] == 0


def test_an_unknown_entity_is_refused(engine):
    """A session can't be opened for an Entity that does not exist."""
    with pytest.raises(MissingSessionEntityError) as error:
        get_session(engine, entity_id=99)
    assert str(error.value) == (
        "The session can't be opened: there is no Entity with id 99."
    )


@pytest.mark.parametrize("error_class", [MissingEntityError, AttributeError])
def test_a_query_without_an_entity_says_what_to_do(engine, error_class):
    """The error names the way to set the session's Entity."""
    with get_session(engine) as session:
        with pytest.raises(error_class, match=r"get_session\(engine, entity_id"):
            session.scalars(select(Account)).all()
        with pytest.raises(error_class, match="session.entity"):
            IncomeStatement(session)

        session.entity = None
        with pytest.raises(error_class, match="session.entity"):
            session.scalars(select(Account)).all()


def test_entities_can_be_looked_up_before_one_is_chosen(engine, entity):
    """The application can still find an Entity and set it on the session itself."""
    with get_session(engine) as session:
        assert not hasattr(session, "entity")
        session.entity = session.get(Entity, entity.id)
        assert session.scalars(select(Account)).all() == []


def test_other_missing_attributes_are_reported_as_usual(engine):
    """Only the Entity gets its own error."""
    with get_session(engine) as session:
        with pytest.raises(AttributeError, match="has no attribute 'entities'"):
            session.entities  # pylint: disable=pointless-statement
