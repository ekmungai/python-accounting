# database/engine.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Database engine configuration.

"""
import weakref

from sqlalchemy import create_engine, event
from python_accounting.config import config

# Weak, so a dead pool's id can never be mistaken for a new pool.
_FOREIGN_KEY_POOLS = weakref.WeakSet()


def enable_sqlite_foreign_keys(db_engine) -> None:
    """
    Switch on foreign key enforcement for a SQLite engine.

    SQLite parses foreign keys but does not enforce them unless each
    connection asks, so orphan rows committed under the default
    configuration. The pragma is set on every connection checkout,
    so connections pooled before this was called are covered too.
    Other dialects enforce foreign keys themselves and are left
    alone. Calling this twice on one engine does nothing the second
    time.

    Args:
        db_engine: The database engine.
    """
    if db_engine.dialect.name != "sqlite" or db_engine.pool in _FOREIGN_KEY_POOLS:
        return
    _FOREIGN_KEY_POOLS.add(db_engine.pool)

    def _pragma(dbapi_connection, _record, _proxy) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    # On the pool, so an engine wrapped by execution_options, which
    # has no info dict of its own, is covered as well.
    event.listen(db_engine.pool, "checkout", _pragma)


database = config.database
engine = create_engine(database["url"], echo=database["echo"]).execution_options(
    include_deleted=database["include_deleted"],
    ignore_isolation=database["ignore_isolation"],
)
enable_sqlite_foreign_keys(engine)
