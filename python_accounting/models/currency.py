# models/currency.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents a Currency as used in Transactions.

"""

from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import String, ForeignKey
from python_accounting.mixins import IsolatingMixin
from python_accounting.models import Recyclable
from python_accounting.exceptions import InvalidDecimalPlacesError
from python_accounting.utils.rounding import MONEY_SCALE


class Currency(IsolatingMixin, Recyclable):
    """Represents a Currency in terms of a label and an ISO Currency Code."""

    __mapper_args__ = {"polymorphic_identity": "Currency"}

    id: Mapped[int] = mapped_column(ForeignKey("recyclable.id"), primary_key=True)
    """(int): The primary key of the Category database record."""
    name: Mapped[str] = mapped_column(String(255))
    """(str): The label of the Currency."""
    code: Mapped[str] = mapped_column(String(3))
    """(str): The ISO 4217 currency code symbol."""
    decimal_places: Mapped[int] = mapped_column(nullable=True)
    """
    (`int`, optional): The decimal places amounts in the Currency are rounded to, e.g. 2
    for EUR and 0 for JPY (see `python_accounting.utils.rounding.iso_decimal_places`). It
    applies to Transactions posted from then on. When it is not set, amounts are rounded to
    4 places.
    """

    def __repr__(self) -> str:
        return f"{self.name} <{self.code}>"

    def validate(self, _) -> None:
        """
        Validates the Currency properties.

        Args:
            session (Session): The accounting session to which the Currency belongs.

        Raises:
            InvalidDecimalPlacesError: If the decimal places are not a whole number from 0
                to 4, the scale of the amount columns.

        Returns:
            None
        """
        if self.decimal_places is not None and self.decimal_places not in range(
            MONEY_SCALE + 1
        ):
            raise InvalidDecimalPlacesError(self.code, self.decimal_places)
