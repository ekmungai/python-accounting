# models/recyclable.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents an interface that relates recycled objects with the recycled models.

"""

from datetime import datetime
from typing import List
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import String, inspect, select
from python_accounting.models import Base
from python_accounting.models.base import UtcDateTime


# Depending on the order in which pylint reads the models, astroid can fail to infer
# that Mapped is generic here, so unsubscriptable-object is a false positive.
# pylint: disable=too-few-public-methods,unsubscriptable-object
class Recyclable(Base):
    """
    Interface for associating recycled objects with its models.
    """

    deleted_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=True)
    """(`datetime`, optional): The time the model was recycled."""
    destroyed_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=True)
    """(`datetime`, optional): The time the model was recycled permanently deleted."""
    recycled_type: Mapped[str] = mapped_column(String(255))
    """(str): The class name of the recycled model."""

    # relationships
    history: Mapped[List["Recycled"]] = relationship()
    """(list): A list of deletions and restorations for the model."""

    __mapper_args__ = {"polymorphic_on": recycled_type}

    def stored_value(self, session, field):
        """
        The value of a field in the database, whatever it has been set to since.

        Args:
            session (Session): The accounting session to which the model belongs.
            field (str): The name of the field, a column of the model's own table.

        Returns:
            The stored value, or None if the model is not saved yet.
        """
        state = inspect(self)
        history = state.attrs[field].history
        if history.deleted:
            # The value was loaded before it was changed: no need to read it again.
            return history.deleted[0]
        if not history.has_changes() and field in state.dict:
            return state.dict[field]
        table = state.mapper.local_table
        return (
            session.connection()
            .execute(select(table.c[field]).where(table.c.id == self.id))
            .scalar()
        )

    def changed_fields(self, session, *fields) -> list:
        """
        The fields whose value differs from the one in the database. A field ending in
        `_id` also counts as changed when its relationship is set to another record.

        Args:
            session (Session): The accounting session to which the model belongs.
            fields (str): The names of the fields to check.

        Returns:
            list: The names of the changed fields, none if the model is not saved yet.
        """
        if self.id is None:
            return []
        state = inspect(self)
        changed = []
        for field in fields:
            relation = field.removesuffix("_id")
            if (
                relation != field
                and relation in state.mapper.relationships
                and state.attrs[relation].history.has_changes()
            ):
                # The id follows the relationship only once the flush is under way.
                related = getattr(self, relation)
                value = related.id if related is not None else None
            elif state.attrs[field].history.has_changes():
                value = getattr(self, field)
            else:
                continue
            if self.stored_value(session, field) != value:
                changed.append(field)
        return changed
