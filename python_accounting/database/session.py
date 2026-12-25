# database/session.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Provides accounting specific overrides for some sqlalchemy session methods.

"""
from typing import TYPE_CHECKING

from sqlalchemy.orm.session import Session

from python_accounting.exceptions import MissingSessionEntityError
from python_accounting.models import Entity
from python_accounting.database.engine import enable_sqlite_foreign_keys
from python_accounting.database.session_overrides import SessionOverridesMixin
from python_accounting.database.accounting_functions import AccountingFunctionsMixin
from python_accounting.database.event_listeners import (
    EventListenersMixin,
    register_listeners,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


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

    def __init__(self, bind=None, info=None, **kwargs) -> None:
        super().__init__(bind=bind, info=info, **kwargs)

    def __getattr__(self, name):
        # Only called for an attribute that is not set. The error is an AttributeError, so
        # hasattr and getattr still work, but says what to do.
        if name == "entity":
            raise MissingSessionEntityError
        raise AttributeError(
            f"{type(self).__name__!r} object has no attribute {name!r}"
        )


register_listeners(AccountingSession)


def _info(engine) -> dict:
    options = engine.get_execution_options()
    return {
        option: options.get(option, False)
        for option in ("include_deleted", "ignore_isolation")
    }


def get_session(engine, entity_id: int = None) -> AccountingSession:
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

    enable_sqlite_foreign_keys(engine)
    session = AccountingSession(bind=engine, info=_info(engine))
    if entity_id is not None:
        entity = session.get(Entity, entity_id)
        if entity is None:
            session.close()
            raise MissingSessionEntityError(entity_id)
        session.entity = entity
    return session


def get_async_session(engine) -> "AsyncSession":
    """
    Construct an accounting session for asyncio. SQLAlchemy needs greenlet for it, which
    `pip install "sqlalchemy[asyncio]"` installs, and an asyncio database driver.

    The library reads and writes the database as records are added, posted and reported on,
    which in asyncio has to happen inside `run_sync`. Put a unit of work in a function
    that takes the accounting session, and await it::

        async with get_async_session(engine) as session:
            await session.run_sync(record_sale, amount)
            await session.commit()

    Args:
        engine (AsyncEngine): The database engine to create a session for.

    Returns:
        AsyncSession: Its `sync_session`, which `run_sync` passes on, is an
        AccountingSession.

    """
    # Imported here because the import itself fails without greenlet.
    from sqlalchemy.ext.asyncio import (  # pylint: disable=import-outside-toplevel
        AsyncSession,
    )

    enable_sqlite_foreign_keys(engine.sync_engine)
    return AsyncSession(
        bind=engine,
        sync_session_class=AccountingSession,
        info=_info(engine.sync_engine),
        expire_on_commit=False,
    )
