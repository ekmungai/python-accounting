# utils/retranslation.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Retranslation of foreign currency monetary items at the closing rate.

At a reporting date, the monetary items of an Entity in foreign Currencies (bank, receivables,
payables and the like) are carried at their amount in their own Currency times the closing
rate, and the difference from their amount in the reporting Currency is an exchange gain or
loss in profit or loss (IAS 21.23 and 21.28, ASC 830-20-35-1 and 35-2). Non-monetary items
stay at their historical rate.

``Retranslation`` works out the differences for review, and ``post`` posts each one as a
Journal Entry in the reporting Currency against the Entity's exchange differences Account.
Unless the reporting date ends its Reporting Period, each is reversed on the next day, so a
later settlement's exchange difference, worked out from the Transactions' own rates, does
not count it again. At the end of a Reporting Period nothing is reversed: the next period's
opening Balances carry the closing rate.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from python_accounting.exceptions import InvalidExchangeRateError
from python_accounting.models.base import check_amount
from python_accounting.models import Account, Entity, ExchangeRate, ReportingPeriod
from python_accounting.utils.dates import get_dates
from python_accounting.utils.exchange_differences import post_exchange_difference
from python_accounting.utils.rounding import money_quantize


@dataclass(frozen=True)
class RetranslationLine:  # pylint: disable=too-many-instance-attributes
    """The retranslation of one foreign currency monetary Account."""

    account: Account
    """(Account): The Account."""
    currency: str
    """(str): The code of the Account's Currency."""
    closing_rate: Decimal
    """(Decimal): The closing rate: reporting Currency units per unit of the Account's."""
    balance: Decimal
    """(Decimal): The Account's balance in its own Currency at the reporting date."""
    local_balance: Decimal
    """(Decimal): Its balance in the reporting Currency before retranslation."""
    retranslated: Decimal
    """(Decimal): The balance times the closing rate, rounded to 4 places."""
    difference: Decimal
    """(Decimal): The retranslated balance less the local balance, debit positive. It is
    posted as a debit to the Account and a credit to the exchange differences Account, so a
    positive difference is a gain, on an asset or a liability."""


class Retranslation:
    """
    The retranslation of an Entity's foreign currency monetary Accounts at a reporting date.

    Building it reads the balances and writes nothing, so the differences can be reviewed;
    ``post`` posts them.

    Args:
        session (Session): The accounting session of the Entity.
        date (datetime): The reporting date. Balances are taken at the end of that day.
        closing_rates (`dict`, optional): Closing rates by Currency id, for Currencies
            whose closing rate is not the Exchange Rate in force on the reporting date.

    Raises:
        InvalidExchangeRateError: If the Entity has no reporting Currency.
        FloatAmountError: If a closing rate given is a float.
        MissingExchangeRateError: If a Currency with a balance to retranslate has no rate
            in force on the reporting date and none is given.
    """

    lines: list
    """(`list` of RetranslationLine): The Accounts whose balance changes, in code order."""

    def __init__(
        self, session, date: datetime, closing_rates: dict = None
    ) -> None:
        self.entity = session.get(Entity, session.entity.id)
        if self.entity.currency_id is None:
            raise InvalidExchangeRateError(
                f"{self.entity.name} has no reporting currency to retranslate to."
            )
        _, self.end_date, _, _ = get_dates(session, None, date)
        self.closing_rates = closing_rates or {}
        # A float rate is refused, as on an Exchange Rate, rather than carrying its
        # binary expansion into the closing rate and the Journal Entry narration.
        for rate in self.closing_rates.values():
            check_amount(rate, self.__class__.__name__, "closing rate")
        self.lines = self._lines(session)

    def __repr__(self) -> str:
        return f"Retranslation as at {self.end_date:%Y-%m-%d}: {len(self.lines)} Accounts"

    def _rate(self, session, currency_id) -> Decimal:
        if currency_id in self.closing_rates:
            rate = Decimal(self.closing_rates[currency_id])
            if rate <= 0:
                raise InvalidExchangeRateError("the rate must be greater than 0.")
            return rate
        return ExchangeRate.get_rate(session, self.entity, currency_id, self.end_date)

    def _lines(self, session) -> list:
        lines = []
        for account in session.scalars(
            select(Account)
            .where(Account.entity_id == self.entity.id)
            .where(Account.currency_id != self.entity.currency_id)
            .order_by(Account.account_code)
        ).all():
            if not account.is_monetary:
                continue
            balance = account.closing_balance(session, self.end_date)
            local_balance = account.closing_balance(session, self.end_date, local=True)
            if balance == 0 and local_balance == 0:
                continue
            rate = self._rate(session, account.currency_id)
            retranslated = money_quantize(
                Decimal(balance) * rate, self.entity.currency.decimal_places
            )
            if retranslated != local_balance:
                lines.append(
                    RetranslationLine(
                        account=account,
                        currency=account.currency.code,
                        closing_rate=rate,
                        balance=balance,
                        local_balance=local_balance,
                        retranslated=retranslated,
                        difference=retranslated - Decimal(local_balance),
                    )
                )
        return lines

    @property
    def total(self) -> Decimal:
        """(Decimal): The net exchange difference, debit positive: positive is a gain."""
        return sum((line.difference for line in self.lines), Decimal(0))

    def post(self, session) -> list:
        """
        Posts the differences, and their reversals on the next day.

        The differences are worked out again first, so anything posted since the
        Retranslation was built is taken into account. Each is a Journal Entry in the
        reporting Currency at the end of the reporting date. Unless that date is the last
        day of its Reporting Period, a reversing Journal Entry is posted at the start of
        the next day. It flushes but does not commit.

        Args:
            session (Session): The accounting session of the Entity.

        Raises:
            MissingExchangeDifferencesAccountError: If the Entity has no exchange
                differences Account.
            InvalidExchangeDifferencesAccountError: If it is not a Non Operating Revenue
                Account in the reporting Currency.

        Returns:
            list: The Journal Entries posted, reversals included.
        """
        self.lines = self._lines(session)
        next_day = datetime(
            self.end_date.year, self.end_date.month, self.end_date.day
        ) + timedelta(days=1)
        period = ReportingPeriod.get_period(session, self.end_date)
        reverse = next_day <= period.interval()["end"]

        journals = []
        for line in self.lines:
            narration = (
                f"Retranslation of {line.account.name} ({line.currency}) at "
                f"{line.closing_rate.normalize()} on {self.end_date:%Y-%m-%d}"
            )
            journals.append(
                post_exchange_difference(
                    session,
                    account_id=line.account.id,
                    adjustment=line.difference,
                    date=self.end_date,
                    narration=narration,
                )
            )
            if reverse:
                journals.append(
                    post_exchange_difference(
                        session,
                        account_id=line.account.id,
                        adjustment=-line.difference,
                        date=next_day,
                        narration=f"Reversal of {narration}",
                    )
                )
        return journals
