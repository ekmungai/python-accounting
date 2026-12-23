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
from sqlalchemy import String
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
