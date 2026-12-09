# models/base.py
# Copyright (C) 2024 - 2028 the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents the Base class for accounting models.

"""
from datetime import datetime
from sqlalchemy import DateTime, event
from sqlalchemy.types import DECIMAL
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, declared_attr
from python_accounting.config import config


def amount_type() -> DECIMAL:
    """
    The column type of amounts and quantities.

    Its precision is `config.database["amount_precision"]` (13 by default, so amounts below one
    billion), with 4 decimal places. It is read when the models are imported, so a different
    precision must be set in config.toml or on the config object before importing them.

    It can be at most 28, the precision of Python's default Decimal context, which the Ledger
    hashing and posting calculations use. It applies to PostgreSQL and MySQL: SQLite stores
    amounts as floating point, which keeps about 15 significant digits whatever the setting.

    Returns:
        DECIMAL: The column type.
    """
    precision = config.database.get("amount_precision", 13)
    if not isinstance(precision, int) or isinstance(precision, bool) or not 5 <= precision <= 28:
        raise ValueError(
            f"amount_precision must be a whole number between 5 and 28, not {precision!r}."
        )
    return DECIMAL(precision=precision, scale=4)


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
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)
    """
    created_at (datetime): The time the database record was created.
    """
    updated_at: Mapped[datetime] = mapped_column(default=datetime.now)
    """
    updated_at (datetime): The time the database record was last modified.
    """

    @declared_attr.directive
    def __tablename__(cls) -> str:  # pylint: disable=no-self-argument
        return cls.__name__.lower()


@event.listens_for(Base, "before_update", propagate=True)
def _set_updated_at(mapper, connection, target) -> None:  # pylint: disable=unused-argument
    """
    Records the modification time of an updated model.

    A column `onupdate` is not enough: for models that inherit from Recyclable, `updated_at` is on
    the recyclable table, which is not updated when only the model's own columns change.
    """
    target.updated_at = datetime.now()
