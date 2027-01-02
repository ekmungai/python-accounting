# models/entity.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents the person, real or artifial engaging in financial Transactions.

"""
from typing import List
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import String, Boolean, ForeignKey
from python_accounting.models import Recyclable, ReportingPeriod
from python_accounting.exceptions import (
    ForeignCurrencyAccountError,
    ForeignCurrencyError,
    InvalidEntityError,
)


# pylint: disable=too-few-public-methods
class Entity(Recyclable):
    """Represents the Reporting Entity."""

    __mapper_args__ = {"polymorphic_identity": "Entity"}

    id: Mapped[int] = mapped_column(ForeignKey("recyclable.id"), primary_key=True)
    """(int): The primary key of the Entity database record."""
    name: Mapped[str] = mapped_column(String(255))
    """(str): The Name of the Entity."""
    multi_currency: Mapped[bool] = mapped_column(Boolean, default=False)
    """
    (`bool`, optional): Determines if the Entity can have Accounts, Transactions and
    opening Balances in currencies other than its reporting Currency. Defaults to False.
    Not applied while the Entity has no reporting Currency.
    """
    mid_year_balances: Mapped[bool] = mapped_column(Boolean, default=False)
    """
    (`bool`, optional): Determines if the Entity
    can have Opening Balances withing the current Reporting Period.
    Defaults to False.
    """
    year_start: Mapped[int] = mapped_column(default=1)
    """
    (`int`, optional): The month at which the Entity's Reporting
    Periods begin, expressed as a number between 1 and 12. Defaults to 1
    (January).
    """
    locale: Mapped[str] = mapped_column(String(5), default="en_GB")
    """(str): The language format to be used to represent amounts. Defaults to en_GB."""
    currency_id: Mapped[int] = mapped_column(ForeignKey("currency.id"), nullable=True)
    """(`int`, optional): The id of the Reporting Currency of the Entity."""
    exchange_differences_account_id: Mapped[int] = mapped_column(
        ForeignKey("account.id", use_alter=True), nullable=True
    )
    """
    (`int`, optional): The id of the Account exchange differences are posted to: a Non
    Operating Revenue Account in the reporting Currency. Needed once an Assignment clears a
    foreign Transaction or Balance at a different rate.
    """
    reporting_period_id: Mapped[int] = mapped_column(
        ForeignKey("reporting_period.id"), nullable=True
    )
    """(`int`, optional): The id of the current Reporting Period of the Entity."""

    # relationships
    currency: Mapped["Currency"] = relationship(foreign_keys=[currency_id])
    """(Currency): The Reporting Currency of the Entity."""
    reporting_period: Mapped["ReportingPeriod"] = relationship(
        foreign_keys=[reporting_period_id]
    )
    """(ReportingPeriod): The current Reporting Period of the Entity."""
    users: Mapped[List["User"]] = relationship(back_populates="entity")
    """(`list` of User): A list of Users that belong to the Entity."""

    def __repr__(self) -> str:
        return self.name

    def check_currency(self, session, currency_id: int, record: str) -> None:
        """
        Refuses a record in a foreign Currency while the Entity is not multi-currency.

        Args:
            session (Session): The accounting session to which the Entity belongs.
            currency_id (int): The id of the Currency of the record.
            record (str): What the record is, for the error, e.g. "an Account".

        Raises:
            ForeignCurrencyError: If the Entity has a reporting Currency, is not
                multi-currency and the record is in another Currency.

        Returns:
            None
        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Currency,
        )

        if self.multi_currency or self.currency_id in (None, currency_id):
            return
        codes = [
            getattr(session.get(Currency, id_), "code", id_)
            for id_ in (self.currency_id, currency_id)
        ]
        error = (
            ForeignCurrencyAccountError
            if record == "an Account"
            else ForeignCurrencyError
        )
        raise error(self.name, *codes, record)

    def validate(self, session) -> None:
        """
        Validates the Entity properties.

        Args:
            session (Session): The accounting session to which the Entity belongs.

        Raises:
            InvalidEntityError: If the name is empty, year_start is
                not a month number, a flag is not a boolean, the
                locale is empty, or the reporting Currency, exchange
                differences Account or current Reporting Period
                being set belongs to another Entity, is deleted or
                does not exist. Fields left unset take their column
                defaults and are not checked here.

        Returns:
            None
        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Account,
            Currency,
        )

        if not isinstance(self.name, str) or not self.name.strip():
            raise InvalidEntityError("the name must not be empty.")
        if self.year_start is not None and (
            isinstance(self.year_start, bool)
            or not isinstance(self.year_start, int)
            or not 1 <= self.year_start <= 12
        ):
            raise InvalidEntityError(
                f"year_start must be a month number from 1 to 12, "
                f"not {self.year_start!r}."
            )
        for flag in ("multi_currency", "mid_year_balances"):
            value = getattr(self, flag)
            if value is not None and not isinstance(value, bool):
                raise InvalidEntityError(f"{flag} must be True or False.")
        if self.locale is not None and (
            not isinstance(self.locale, str) or not self.locale.strip()
        ):
            raise InvalidEntityError("the locale must not be empty.")

        # Only a reference that is being set is checked. One that was
        # saved before and whose record was deleted since must not
        # stop the Entity from being saved: the session saves it when
        # it starts each new Reporting Period.
        references = {
            "currency_id": Currency,
            "exchange_differences_account_id": Account,
            "reporting_period_id": ReportingPeriod,
        }
        fields = (
            references
            if self.id is None
            else self.changed_fields(session, *references)
        )
        for field in fields:
            model = references[field]
            target_id = getattr(self, field)
            if target_id is None:
                continue
            target = session.get(
                model, target_id, ignore_isolation=True, include_deleted=True
            )
            if (
                target is None
                or target.entity_id != self.id
                or target.deleted_at is not None
                or target.destroyed_at is not None
            ):
                raise InvalidEntityError(
                    f"{field} must name a record of this Entity."
                )
