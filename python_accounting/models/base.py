# models/base.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents the Base class for accounting models.

"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from sqlalchemy import DateTime, MetaData
from sqlalchemy.types import TypeDecorator
from sqlalchemy.types import DECIMAL
from sqlalchemy.dialects import mysql
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, declared_attr, validates
from sqlalchemy.sql.expression import FunctionElement
from python_accounting.config import config
from python_accounting.exceptions import FloatAmountError, InvalidAmountError


class UtcNow(FunctionElement):  # pylint: disable=abstract-method,too-many-ancestors
    """The current UTC time, as a server-side default.

    Compiled per dialect: PostgreSQL `timezone('UTC', now())`, MySQL
    and MariaDB `UTC_TIMESTAMP(6)`, anything else `CURRENT_TIMESTAMP`
    (which is already UTC on SQLite). The Python-side `func.now()`
    is not used: it gives the database server's local time on
    PostgreSQL and MySQL, which would put Core inserts in a
    different time zone from ORM rows.
    """

    type = DateTime()
    inherit_cache = True


@compiles(UtcNow)
def _utc_now_default(element, compiler, **kwargs):  # pylint: disable=unused-argument
    return "CURRENT_TIMESTAMP"


@compiles(UtcNow, "postgresql")
def _utc_now_postgresql(element, compiler, **kwargs):  # pylint: disable=unused-argument
    return "timezone('UTC', now())"


@compiles(UtcNow, "mysql", "mariadb")
def _utc_now_mysql(element, compiler, **kwargs):  # pylint: disable=unused-argument
    return "UTC_TIMESTAMP(6)"


class UtcDateTime(TypeDecorator):  # pylint: disable=abstract-method,too-many-ancestors
    """A timestamp column stored as a naive UTC wall time.

    The columns are `TIMESTAMP WITHOUT TIME ZONE` (DATETIME(6) on
    MySQL and MariaDB). A timezone-aware value is converted to UTC
    and its timezone dropped before it is sent, because some drivers
    send the offset along and the database then converts the value to
    its session time zone: psycopg2 binds an aware datetime as
    `timestamptz`, which PostgreSQL stores as the session's local wall
    time. Naive values are sent unchanged.
    """

    impl = DateTime
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name in ("mysql", "mariadb"):
            return dialect.type_descriptor(mysql.DATETIME(fsp=6))
        return dialect.type_descriptor(DateTime())

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value


def check_amount(value, classname, attribute="amount") -> None:
    """
    Refuse a value that cannot be an amount, quantity or rate.

    A float is refused as before, naming the field, rather than being
    coerced silently: Decimal(float) would carry the exact binary
    expansion into the money value. A boolean is not an amount even
    though Python counts True as 1, and Infinity and NaN would poison
    every total they entered. None is left to the caller, whose field
    may be optional.

    Args:
        value: The value given for the field.
        classname (str): The model in question.
        attribute (str): The field name.

    Raises:
        FloatAmountError: If the value is a float.
        InvalidAmountError: If the value is a boolean or not finite.
    """
    if isinstance(value, bool):
        raise InvalidAmountError(classname, attribute, "cannot be a boolean")
    if isinstance(value, float):
        raise FloatAmountError(classname, attribute)
    if isinstance(value, str):
        # Rates accept strings and convert with Decimal(value), so
        # "Infinity" and "NaN" must be refused here as well.
        try:
            value = Decimal(value)
        except InvalidOperation:
            raise InvalidAmountError(
                classname, attribute, "must be a finite number"
            ) from None
    if isinstance(value, Decimal) and not value.is_finite():
        raise InvalidAmountError(classname, attribute, "must be a finite number")


def amount_type() -> DECIMAL:
    """
    The column type of amounts and quantities.

    Its precision is `config.database["amount_precision"]` (19 by default, so 15 integer
    digits and amounts well past one billion), with 4 decimal places. It is read when the
    models are imported, so a different precision must be set in config.toml or on the
    config object before importing them.

    It can be at most 28, the precision of Python's default Decimal context, which the Ledger
    hashing and posting calculations use. The default stays below that because sums are
    computed in the same 28-digit context: columns of 28 digits could produce sums that are
    rounded silently. It applies to PostgreSQL and MySQL: SQLite stores amounts as floating
    point, which keeps about 15 significant digits whatever the setting.

    Returns:
        DECIMAL: The column type.
    """
    precision = config.database.get("amount_precision", 19)
    if not isinstance(precision, int) or isinstance(precision, bool) or not 5 <= precision <= 28:
        raise ValueError(
            f"amount_precision must be a whole number between 5 and 28, not {precision!r}."
        )
    return DECIMAL(precision=precision, scale=4)


# pylint: disable=too-few-public-methods
RATE_SCALE = 10
"""(int): The decimal places of exchange rates.

Kept apart from the 4 places of amounts: a rate such as 0.0000578 (IDR to EUR) rounded to 4
places would be 0.0001, 73% too high, and smaller rates would round to 0.
"""


def rate_type() -> DECIMAL:
    """
    The column type of exchange rates: 20 digits, 10 of them decimals.

    Returns:
        DECIMAL: The column type.
    """
    return DECIMAL(precision=20, scale=RATE_SCALE)


class Base(DeclarativeBase):
    """The accounting model base class"""

    # Foreign keys get deterministic names, so the test fixture can
    # drop the tables on MySQL and PostgreSQL: drop_all emits DROP
    # CONSTRAINT for the deferred entity_id foreign keys, and the
    # compilers refuse to emit the drop for an unnamed constraint.
    # The name is per table, column, and referred table, so it is
    # unique on every backend, including MySQL, which needs
    # constraint names unique across the schema.
    #
    # The schema is the configured one, if any. Foreign keys that name
    # only a table are looked up in the same schema.
    metadata = MetaData(
        schema=config.database.get("schema"),
        naming_convention={
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        }
    )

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
        UtcDateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        server_default=UtcNow(),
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
        UtcDateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        server_default=UtcNow(),
    )
    """
    updated_at (datetime): The time the database record was last modified.

    Stored as timezone-aware UTC, as for created_at. It is refreshed
    by the AccountingSession before_flush hook for ORM writes and
    explicitly in the Core write paths (the reporting-period repair),
    so no write path leaves it stale.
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
# library timestamps refreshed on update.
