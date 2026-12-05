# models/base.py
# Copyright (C) 2024 - 2028 the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents the Base class for accounting models.

"""
from datetime import datetime, timedelta, timezone
from sqlalchemy import DateTime, func
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    declared_attr,
    validates,
)


# pylint: disable=too-few-public-methods
class Base(DeclarativeBase):
    """The accounting model base class"""

    # MySQL rounds DATETIME to the second by default, which changes the dates that
    # Ledger hashes are verified against.
    type_annotation_map = {
        datetime: DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")
    }

    id: Mapped[int] = mapped_column(primary_key=True)
    """
    id (int): The primary key of the model database record.
    """
    created_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        server_default=func.now(),
    )
    """
    created_at (datetime): The time the database record was created.

    Stored as timezone-aware UTC. The Python-side default supplies
    it for ORM inserts; the server default supplies it for Core or
    direct SQL inserts that omit the column, so the column is never
    NULL. (The database drops the timezone on storage, so a value
    read back is naive; its wall time is UTC.)
    """
    updated_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        server_default=func.now(),
    )
    """
    updated_at (datetime): The time the database record was last modified.

    Stored as timezone-aware UTC, as for created_at. It is refreshed
    by the AccountingSession before_flush hook for ORM writes and
    explicitly in the Core write paths (the Ledger tail rehash and
    the reporting-period repair), so no write path leaves it stale.
    """

    @validates("created_at", "updated_at")
    def _validate_utc_timestamp(self, key, value):
        """Reject an explicit timestamp that is naive or not UTC.

        Callers must not supply their own timestamps in local time:
        a naive value has no timezone to interpret, and a non-UTC
        value would be stored as a UTC wall time it is not. The
        library's own defaults and refreshes always pass aware UTC.
        Values read back from the database bypass validation (loads
        do not go through validators), so the naive wall times the
        database returns are not rejected here.
        """
        if value is None:
            return value
        if value.tzinfo is None or value.utcoffset() != timedelta(0):
            raise ValueError(
                f"{key} must be a timezone-aware UTC datetime, "
                f"got {value!r}."
            )
        return value

    @declared_attr.directive
    def __tablename__(cls) -> str:  # pylint: disable=no-self-argument
        return cls.__name__.lower()


# Note: there is no mapper-global before_update timestamp listener
# here any more. The `updated_at` refresh lives in the
# AccountingSession-scoped before_flush hook
# (database/event_listeners.py), so a plain Session no longer gets
# library timestamps refreshed on update; see fix/listener-scope.
