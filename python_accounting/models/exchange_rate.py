# models/exchange_rate.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents the rate between a foreign Currency and the Entity's reporting Currency.

"""
from datetime import datetime
from decimal import Decimal
from sqlalchemy import ForeignKey, or_, select
from sqlalchemy.orm import Mapped, mapped_column, relationship
from python_accounting.mixins import IsolatingMixin
from python_accounting.models.base import rate_type
from python_accounting.models import Recyclable
from python_accounting.exceptions import (
    FloatAmountError,
    InvalidExchangeRateError,
    MissingExchangeRateError,
    OverlappingExchangeRateError,
)


class ExchangeRate(IsolatingMixin, Recyclable):
    """
    The rate of a foreign Currency against the Entity's reporting Currency, over a period.

    The rate is the number of reporting Currency units that one unit of the foreign Currency
    is worth: an amount in the reporting Currency is the foreign amount times the rate. With
    a reporting Currency of USD, a EUR rate of 1.08 means 1 EUR = 1.08 USD.

    The library stores rates and never fetches them. A Transaction takes the rate in force
    on its date when it is posted and keeps a copy of it, so changing or deleting a rate
    later does not change anything already posted.
    """

    __tablename__ = "exchange_rate"
    __mapper_args__ = {"polymorphic_identity": "ExchangeRate"}

    id: Mapped[int] = mapped_column(ForeignKey("recyclable.id"), primary_key=True)
    """(int): The primary key of the Exchange Rate database record."""
    currency_id: Mapped[int] = mapped_column(ForeignKey("currency.id"))
    """(int): The id of the foreign Currency the rate is for."""
    valid_from: Mapped[datetime] = mapped_column()
    """(datetime): The first day on which the rate is in force. The time of day is
    dropped: the rate is in force from the start of that day."""
    valid_to: Mapped[datetime] = mapped_column(nullable=True)
    """(`datetime`, optional): The last day on which the rate is in force, all of it.
    The time of day is dropped. None means the rate stays in force until a later rate
    starts."""
    rate: Mapped[Decimal] = mapped_column(rate_type())
    """(Decimal): Reporting Currency units per one unit of the foreign Currency."""

    # relationships
    currency: Mapped["Currency"] = relationship(foreign_keys=[currency_id])
    """(Currency): The foreign Currency the rate is for."""

    def __repr__(self) -> str:
        return f"{self.currency} @ {self.rate} from {self.valid_from:%Y-%m-%d}"

    @staticmethod
    def get_rate(session, entity, currency_id: int, date: datetime) -> Decimal:
        """
        Gets the rate of a Currency against the Entity's reporting Currency on a date.

        Args:
            session (Session): The accounting session.
            entity (Entity): The Entity whose rates are used.
            currency_id (int): The id of the Currency.
            date (datetime): The date the rate is needed for.

        Raises:
            MissingExchangeRateError: If no rate for the Currency is in force on the date.

        Returns:
            Decimal: 1 for the Entity's reporting Currency, or when the Entity has none;
            otherwise the rate in force on the date.
        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Currency,
        )

        if entity.currency_id is None or currency_id == entity.currency_id:
            return Decimal(1)

        # Rates run over whole days, stored at midnight: a rate whose valid_to is
        # 30 June is in force at any time on 30 June.
        day = _start_of_day(date)
        rate = session.scalars(
            select(ExchangeRate.rate)
            .where(ExchangeRate.entity_id == entity.id)
            .where(ExchangeRate.currency_id == currency_id)
            .where(ExchangeRate.valid_from <= day)
            .where(
                or_(ExchangeRate.valid_to.is_(None), ExchangeRate.valid_to >= day)
            )
            .order_by(ExchangeRate.valid_from.desc())
            .limit(1)
        ).first()
        if rate is None:
            currency = session.get(Currency, currency_id)
            raise MissingExchangeRateError(
                currency.code if currency else currency_id, date
            )
        return Decimal(rate)

    def validate(self, session) -> None:
        """
        Validates the Exchange Rate properties.

        Args:
            session (Session): The accounting session to which the Exchange Rate belongs.

        Raises:
            FloatAmountError: If the rate is a float.
            InvalidExchangeRateError: If the rate is not positive, it ends before it starts,
                the Entity has no reporting Currency, or the Currency is the Entity's
                reporting Currency, whose rate is always 1.
            OverlappingExchangeRateError: If another rate for the Currency is in force on
                any of the same dates.

        Returns:
            None
        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Currency,
            Entity,
        )

        # L2: a float rate is rejected, as a float Tax rate is, rather
        # than carrying its binary expansion into converted amounts.
        if isinstance(self.rate, float):
            raise FloatAmountError(self.__class__.__name__, "rate")

        if self.rate is None or Decimal(self.rate) <= 0:
            raise InvalidExchangeRateError("the rate must be greater than 0.")

        self.valid_from = _start_of_day(self.valid_from)
        if self.valid_to is not None:
            self.valid_to = _start_of_day(self.valid_to)

        if self.valid_to is not None and self.valid_to < self.valid_from:
            raise InvalidExchangeRateError("valid_to is before valid_from.")

        entity = session.get(Entity, self.entity_id)
        if entity.currency_id is None:
            raise InvalidExchangeRateError(
                f"{entity.name} has no reporting currency to convert to."
            )
        if self.currency_id == entity.currency_id:
            raise InvalidExchangeRateError(
                "the reporting currency's rate is always 1 and is not stored."
            )

        overlapping = (
            select(ExchangeRate.id)
            .where(ExchangeRate.entity_id == self.entity_id)
            .where(ExchangeRate.currency_id == self.currency_id)
            .where(
                or_(ExchangeRate.valid_to.is_(None), ExchangeRate.valid_to >= self.valid_from)
            )
        )
        if self.valid_to is not None:
            overlapping = overlapping.where(ExchangeRate.valid_from <= self.valid_to)
        if self.id is not None:
            overlapping = overlapping.where(ExchangeRate.id != self.id)
        if session.scalars(overlapping.limit(1)).first() is not None:
            currency = session.get(Currency, self.currency_id)
            raise OverlappingExchangeRateError(
                currency.code if currency else self.currency_id
            )


def _start_of_day(date: datetime) -> datetime:
    """Midnight at the start of the date's day."""
    return datetime(date.year, date.month, date.day)
