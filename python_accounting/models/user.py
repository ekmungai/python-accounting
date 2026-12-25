# models/user.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents an authenicatable User with access to an Entity.

"""

import re

from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import String, func, select
from python_accounting.mixins import IsolatingMixin
from python_accounting.exceptions import InvalidUserError
from .base import Base


class User(IsolatingMixin, Base):
    """Represents an authenticatable User with access to an Entity."""

    name: Mapped[str] = mapped_column(String(255))
    """(str): The name of the User."""
    email: Mapped[str] = mapped_column(String(255))
    """(str): A unique email to identify the User."""

    def __repr__(self) -> str:
        return f"{self.name} <{self.email}>"

    def validate(self, session) -> None:
        """
        Validates the User properties.

        Args:
            session (Session): The accounting session to which the User belongs.

        Raises:
            InvalidUserError: If the name is empty, the email does not
                look like an email address, or the Entity already has
                a User with that email, whatever its capitals. The
                same email in another Entity is a different User and
                is allowed.

        Returns:
            None
        """
        if not isinstance(self.name, str) or not self.name.strip():
            raise InvalidUserError("the name must not be empty.")
        if not isinstance(self.email, str) or not re.fullmatch(
            r"[^@\s]+@[^@\s]+\.[^@\s]+", self.email
        ):
            raise InvalidUserError(
                f"the email must be an email address, not {self.email!r}."
            )
        duplicate = session.scalar(
            select(User.id)
            .where(User.entity_id == self.entity_id)
            .where(func.lower(User.email) == self.email.lower())
            .where(User.id != self.id)
            .execution_options(ignore_isolation=True)
        )
        pending = any(
            other is not self
            and isinstance(other, User)
            and other.entity_id == self.entity_id
            and isinstance(other.email, str)
            and other.email.lower() == self.email.lower()
            for other in session.new
        )
        if duplicate is not None or pending:
            raise InvalidUserError(
                f"this Entity already has a User with email {self.email}."
            )
