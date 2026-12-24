# tests/test_entity_relationship_loads.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""An Entity loaded in a new session loads its Reporting Period and Currency."""

from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from python_accounting.database.session import get_session
from python_accounting.models import Account, Balance, Currency, Entity
from python_accounting.transactions import ClientInvoice


@pytest.fixture
def entity_id(engine):
    """An Entity with a reporting Currency and a receivable Account, saved and closed."""
    with get_session(engine) as session:
        entity = Entity(name="Acme")
        session.add(entity)
        session.commit()
        currency = Currency(name="US Dollars", code="USD", entity_id=entity.id)
        session.add(currency)
        session.commit()
        entity.currency_id = currency.id
        session.add(
            Account(
                name="Client",
                account_type=Account.AccountType.RECEIVABLE,
                currency_id=currency.id,
                entity_id=entity.id,
            )
        )
        session.commit()
        return entity.id


def _bound_by_hand(engine, entity_id):
    session = get_session(engine)
    session.entity = session.get(Entity, entity_id)
    return session


@pytest.mark.parametrize(
    "open_session",
    [
        lambda engine, entity_id: get_session(engine, entity_id=entity_id),
        _bound_by_hand,
    ],
    ids=["get_session(entity_id)", "session.entity set"],
)
def test_a_new_session_loads_the_entity_period_and_currency(
    engine, entity_id, open_session
):
    """The Entity is loaded before the session has one: its relationships still load."""
    with open_session(engine, entity_id) as session:
        assert session.entity.reporting_period is not None
        assert session.entity.reporting_period.calendar_year == datetime.today().year
        assert session.entity.currency.code == "USD"


def test_an_opening_balance_can_be_added_in_a_new_session(engine, entity_id):
    """A Balance is filed in the session Entity's current Reporting Period."""
    with get_session(engine, entity_id=entity_id) as session:
        client = session.scalar(select(Account).where(Account.name == "Client"))
        balance = Balance(
            transaction_date=datetime(datetime.today().year - 1, 12, 1),
            transaction_type=ClientInvoice(
                account_id=client.id, entity_id=entity_id
            ).transaction_type,
            amount=Decimal(100),
            balance_type=Balance.BalanceType.DEBIT,
            account_id=client.id,
            entity_id=entity_id,
        )
        session.add(balance)
        session.commit()
        assert balance.reporting_period_id == session.entity.reporting_period_id


def test_another_entity_loads_its_own_period(engine, entity_id):
    """Selecting another Entity is allowed, and its relationships are its own."""
    with get_session(engine) as session:
        other = Entity(name="Other")
        session.add(other)
        session.commit()
        other_id = other.id

    with get_session(engine, entity_id=entity_id) as session:
        other = session.get(Entity, other_id)
        assert other.reporting_period is not None
        assert other.reporting_period.entity_id == other_id
