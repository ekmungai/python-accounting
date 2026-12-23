# database/session.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Provides accounting specific overrides for some sqlalchemy session methods.

"""
from sqlalchemy.orm.session import Session

from python_accounting.exceptions import MissingSessionEntityError
from python_accounting.models import Entity
from python_accounting.database.session_overrides import SessionOverridesMixin
from python_accounting.database.accounting_functions import AccountingFunctionsMixin
from python_accounting.database.event_listeners import (
    EventListenersMixin,
    register_listeners,
)


class AccountingSession(
    SessionOverridesMixin, EventListenersMixin, AccountingFunctionsMixin, Session
):
    """
    Custom methods specific to accounting.

    Attributes:
        entity (Entity): The Entity currently associated with the session. All database
            queries will be scoped to this entity.
    """

    entity: Entity

    def __init__(self, bind=None, info=None) -> None:
        super().__init__(bind=bind, info=info)

    def __getattr__(self, name):
        # Only called for an attribute that is not set. The error is an AttributeError, so
        # hasattr and getattr still work, but says what to do.
        if name == "entity":
            raise MissingSessionEntityError
        raise AttributeError(
            f"{type(self).__name__!r} object has no attribute {name!r}"
        )


register_listeners(AccountingSession)


def get_session(engine, entity_id: int = None) -> Session:
    """
    Construct the accounting session.

    Args:
        engine: The database engine to create a session for.
        entity_id (`int`, optional): The id of the Entity to scope the session to. Pass it
            when the session's first step may be a query or a report. Without it, the
            session takes the Entity of the first record added to it, or the one
            `session.entity` is set to.

    Raises:
        MissingSessionEntityError: If there is no Entity with the given id.

    Returns:
        AccountingSession.

    """

    session = AccountingSession(
        bind=engine,
        info={
            "include_deleted": engine.get_execution_options().get(
                "include_deleted", False
            ),
            "ignore_isolation": engine.get_execution_options().get(
                "ignore_isolation", False
            ),
        },
    )
    if entity_id is not None:
        entity = session.get(Entity, entity_id)
        if entity is None:
            session.close()
            raise MissingSessionEntityError(entity_id)
        session.entity = entity
    return session
