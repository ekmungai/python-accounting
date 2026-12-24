# tests/test_entity_statement_isolation.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""A statement that starts with Entity is confined to the session's Entity, like any other."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from python_accounting.database.session import get_session
from python_accounting.exceptions import MissingSessionEntityError
from python_accounting.models import Currency, Entity

ENTITY = aliased(Entity)
CURRENCY = aliased(Currency)

STATEMENTS = {
    "both models": select(Entity, Currency.code).join(
        Currency, Currency.entity_id == Entity.id
    ),
    "columns": select(Entity.name, Currency.code).join(
        Currency, Currency.entity_id == Entity.id
    ),
    "aliases": select(ENTITY.name, CURRENCY.code).join(
        CURRENCY, CURRENCY.entity_id == ENTITY.id
    ),
    "subquery": select(
        Entity.name,
        select(func.min(Currency.code))
        .where(Currency.entity_id == Entity.id)
        .scalar_subquery(),
    ),
}


@pytest.fixture
def entities(engine):
    """Two Entities, each with a Currency of its own."""
    ids = {}
    for name, code in (("First", "USD"), ("Second", "EUR")):
        with get_session(engine) as session:
            entity = Entity(name=name)
            session.add(entity)
            session.commit()
            session.add(Currency(name=code, code=code, entity_id=entity.id))
            session.commit()
            ids[code] = entity.id
    return ids


@pytest.mark.parametrize("name", STATEMENTS)
@pytest.mark.parametrize("code", ["USD", "EUR"])
def test_a_statement_starting_with_entity_is_isolated(engine, entities, name, code):
    """Only the session Entity's records come back."""
    with get_session(engine, entity_id=entities[code]) as session:
        found = {row[1] for row in session.execute(STATEMENTS[name])} - {None}
        assert found == {code}


def test_nothing_is_returned_before_the_session_has_an_entity(engine, entities):
    """Without an Entity there is nothing to confine to, so no records come back."""
    assert entities
    with get_session(engine) as session:
        assert session.execute(STATEMENTS["both models"]).all() == []
        for name in ("columns", "aliases", "subquery"):
            with pytest.raises(MissingSessionEntityError):
                session.execute(STATEMENTS[name])


def test_isolation_can_still_be_turned_off(engine, entities):
    """The documented option returns every Entity's records."""
    assert entities
    with get_session(engine) as session:
        rows = session.execute(
            STATEMENTS["both models"].execution_options(ignore_isolation=True)
        )
        assert {row[1] for row in rows} == {"USD", "EUR"}
