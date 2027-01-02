# models/balance.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents the amount outstanding on a Transaction from a previous Reporting Period.

"""
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import Boolean, String, ForeignKey, Enum, false, inspect, select
from python_accounting.models.base import amount_type, check_amount, rate_type
from python_accounting.models import (
    Recyclable,
    Account,
    Currency,
    ReportingPeriod,
    Transaction,
)
from python_accounting.exceptions import (
    CarriedForwardBalanceError,
    ClosedReportingPeriodError,
    InvalidBalanceAccountError,
    InvalidBalanceTransactionError,
    NegativeValueError,
    InvalidBalanceDateError,
    InvalidExchangeRateError,
    MixedCurrencyError,
)
from python_accounting.mixins import IsolatingMixin, ClearingMixin

CARRYING_FORWARD = "carrying_forward"
"""(str): The session.info key set while closing a Reporting Period replaces the Balances it
carried forward before."""


class Balance(IsolatingMixin, ClearingMixin, Recyclable):
    """Represents a Balance brought down from previous Reporting Periods."""

    BalanceType = StrEnum("BalanceType", {"DEBIT": "Debit", "CREDIT": "Credit"})
    """(StrEnum): The double entry types of Balances."""
    BalanceTransactions = StrEnum(
        "BalanceTransactions",
        {
            t.name: t.value
            for t in [
                Transaction.TransactionType.CLIENT_INVOICE,
                Transaction.TransactionType.SUPPLIER_BILL,
                Transaction.TransactionType.JOURNAL_ENTRY,
            ]
        },
    )
    """(StrEnum): A list of Transaction Types that can have Balances."""

    __mapper_args__ = {"polymorphic_identity": "Balance"}

    id: Mapped[int] = mapped_column(ForeignKey("recyclable.id"), primary_key=True)
    """(int): The primary key of the Account database record."""
    transaction_date: Mapped[datetime] = mapped_column()
    """(datetime): The date of the Balance Transaction."""
    reference: Mapped[str] = mapped_column(String(255), nullable=True)
    """(`str`, optional): Identifying information about the Balance Transaction."""
    transaction_no: Mapped[str] = mapped_column(String(255))
    """(str): The Transaction number of the Balance Transaction."""
    transaction_type: Mapped[StrEnum] = mapped_column(Enum(BalanceTransactions))
    """(TransactionType): The Transaction type of the Balance Transaction."""
    amount: Mapped[Decimal] = mapped_column(amount_type())
    """(Decimal): The amount outstanding on the Balance Transaction, in its Currency."""
    exchange_rate: Mapped[Decimal] = mapped_column(rate_type())
    """
    (`Decimal`, optional): Reporting Currency units per one unit of the Balance's Currency.
    1 for a Balance in the Entity's reporting Currency. Otherwise, when it is not set, the
    Exchange Rate in force on the Balance's transaction date. A foreign Balance of a monetary
    Account should carry the rate it was last measured at, usually the closing rate of the
    previous period, so set it when that differs.
    """
    local_amount: Mapped[Decimal] = mapped_column(amount_type())
    """(Decimal): The amount in the Entity's reporting Currency: the amount times
    the exchange rate, rounded to 4 places. Recomputed from the amount whenever the Balance
    is saved, so saving it again never converts it twice."""
    balance_type: Mapped[StrEnum] = mapped_column(Enum(BalanceType))
    """(BalanceType): The side of the double entry to post the Balance amount."""
    carried_forward: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false()
    )
    """(bool): Whether closing the previous Reporting Period created the Balance (see
    `python_accounting.utils.year_end`). It is then an Account's total rather than an open
    item: schedules leave it out and it cannot be cleared, changed or deleted."""
    currency_id: Mapped[int] = mapped_column(ForeignKey("currency.id"))
    """(int): The id of the Currency model associated with the Balance."""
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"))
    """(int): The id of the Account model to which the Balance belongs."""
    reporting_period_id: Mapped[int] = mapped_column(ForeignKey("reporting_period.id"))
    """(int): The id of the Reporting Period model to which the Balance belongs."""

    # relationships
    currency: Mapped["Currency"] = relationship(foreign_keys=[currency_id])
    """(Currency): The Currency model associated with the Balance."""
    account: Mapped["Account"] = relationship(foreign_keys=[account_id])
    """(Account): The Account model to which the Balance belongs."""
    reporting_period: Mapped["ReportingPeriod"] = relationship(
        foreign_keys=[reporting_period_id]
    )
    """(ReportingPeriod): The Reporting Period model to which the Balance belongs."""

    def __repr__(self) -> str:
        return f"{self.account} {self.reporting_period}: {self.amount}"

    @property
    def is_posted(self) -> bool:
        """is_posted analog for the assignment model."""
        return True

    @property
    def credited(self) -> bool:
        """credited analog for the assignment model."""
        return self.balance_type == Balance.BalanceType.CREDIT

    @property
    def compound(self) -> bool:
        """compound analog for the assignment model."""
        return False

    @staticmethod
    def opening_trial_balance(session, year: int = None) -> dict:
        """
        Gets the total opening balances for the Entity's accounts for the given year.

        Args:
            session (Session): The accounting session to which the Account belongs.
            year (`int`, optional): The calendar year to retrieve the opening
                trial balance for. Defaults to the Balance's Entity current Reporting
                Period's calendar year.

        Returns:
            dict: With a A summary of the debit and credit balances of the Accounts
            together with a list of the Accounts themselves.
                - debits (Decimal): The total debit balance.
                - credits (Decimal): The total credit balance, returned as
                    a positive total (L11).
                - accounts (Decimal): Accounts constituting the opening trial balance.

        """
        balances = {"debits": 0, "credits": 0, "accounts": []}
        currencies = set()
        year = session.entity.reporting_period.calendar_year if not year else year

        # L5: explicit entity filter; see Account.section_balances.
        for account in session.scalars(
            select(Account).filter(Account.entity_id == session.entity.id)
        ).all():
            balance = account.opening_balance(session, year, local=True)
            if balance != 0:
                # As the statements do: amounts in different
                # currencies are not added together. With a reporting
                # currency every balance is in it; without one, each
                # Account's balance is in its own currency.
                currencies.add(account.balance_currency_code(local=True))
                balances["accounts"].append(account)
                if balance > 0:
                    balances["debits"] += balance
                else:
                    # L11: credits are returned as a positive total. The
                    # opening balance itself is negative for a credit
                    # balance, so it is subtracted, not added.
                    balances["credits"] -= balance
        if len(currencies) > 1:
            raise MixedCurrencyError(currencies)
        return balances

    def _currency_changed(self, session) -> bool:
        """
        Whether a saved Balance has moved to an Account in another currency without
        this save setting its rate: its stored rate was for the old currency.
        """
        if self.id is None or inspect(self).attrs.exchange_rate.history.added:
            return False
        stored = session.scalar(select(Balance.currency_id).where(Balance.id == self.id))
        return stored is not None and stored != self.currency_id

    def _convert(self, session) -> None:
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Entity,
            ExchangeRate,
        )
        from python_accounting.utils.rounding import (  # pylint: disable=import-outside-toplevel
            money_quantize,
        )

        entity = session.get(Entity, self.entity_id)
        stale = self._currency_changed(session)
        if entity.currency_id is None or self.currency_id == entity.currency_id:
            if (
                self.exchange_rate is not None
                and Decimal(self.exchange_rate) != 1
                and not stale
            ):
                raise InvalidExchangeRateError(
                    "a Balance in the reporting currency has a rate of 1."
                )
            self.exchange_rate = Decimal(1)
        elif self.exchange_rate is None or stale:
            self.exchange_rate = ExchangeRate.get_rate(
                session, entity, self.currency_id, self.transaction_date
            )
        elif Decimal(self.exchange_rate) <= 0:
            raise InvalidExchangeRateError("the rate must be greater than 0.")
        if self.amount is not None:
            self.local_amount = money_quantize(
                Decimal(self.amount) * Decimal(self.exchange_rate),
                entity.currency.decimal_places if entity.currency else None,
            )

    def _check_period_open(self, session, reporting_period) -> None:
        periods = [reporting_period]
        if (
            self.id is None
            and self.carried_forward
            and not session.info.get(CARRYING_FORWARD)
        ):
            # Only closing a Reporting Period makes one
            raise CarriedForwardBalanceError
        if self.id is not None:
            if not self.changed_fields(
                session,
                "local_amount",
                "carried_forward",
                "amount",
                "exchange_rate",
                "balance_type",
                "transaction_date",
                "transaction_type",
                "account_id",
                "reporting_period_id",
                "entity_id",
            ):
                return
            if self.stored_value(session, "carried_forward") or self.carried_forward:
                raise CarriedForwardBalanceError
            periods.append(
                session.get(
                    ReportingPeriod, self.stored_value(session, "reporting_period_id")
                )
            )
        for period in periods:
            if period.status == ReportingPeriod.Status.CLOSED:
                raise ClosedReportingPeriodError(period)

    def validate_delete(self, session) -> None:
        """
        Validates if the Balance can be deleted.

        Args:
            session (Session): The accounting session to which the Balance belongs.

        Raises:
            ClosedReportingPeriodError: If the Balance's Reporting Period is closed.
            CarriedForwardBalanceError: If the Balance was carried forward from the previous
                Reporting Period.

        Returns:
            None
        """
        period = session.get(ReportingPeriod, self.reporting_period_id)
        if period.status == ReportingPeriod.Status.CLOSED:
            raise ClosedReportingPeriodError(period)
        if self.carried_forward and not session.info.get(CARRYING_FORWARD):
            raise CarriedForwardBalanceError

    def validate_restore(self, session) -> None:
        """
        Validates if the Balance can be restored: a closed Reporting Period's figures are
        final, whether a Balance is added to it anew or brought back.

        Args:
            session (Session): The accounting session to which the Balance belongs.

        Raises:
            ClosedReportingPeriodError: If the Balance's Reporting Period is closed.

        Returns:
            None
        """
        self.validate_delete(session)

    def validate(self, session) -> None:
        # pylint: disable=line-too-long
        """
        Validates the Balance properties.

        Args:
            session (Session): The accounting session to which the Balance belongs.

        Raises:
            NegativeValueError: If the Balance amount is less than 0.
            InvalidBalanceAccountError: If the Balance main Account is an Income Statement Account.
            InvalidBalanceTransactionError: If the Balance Transaction type is not one of the Balance Transaction types.
            InvalidBalanceDateError: If the Balance Transaction date is within its reporting period and the Entity does not allow mid year balances.
            FloatAmountError: If the Balance amount or exchange rate is a float.
            ForeignCurrencyError: If the Account is in a foreign Currency and the Entity is not multi-currency.
            CarriedForwardBalanceError: If the Balance was carried forward and is changed.
            ClosedReportingPeriodError: If the Balance is added to, changed in or moved out of a closed Reporting Period.

        Returns:
            None
        """
        # pylint:enable=line-too-long
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Entity,
        )
        from python_accounting.reports import (  # pylint: disable=import-outside-toplevel
            IncomeStatement,
        )

        # L2: a float amount is rejected at the validation boundary,
        # naming the field, rather than being coerced silently.
        check_amount(self.amount, self.__class__.__name__, "amount")
        check_amount(self.exchange_rate, self.__class__.__name__, "exchange_rate")

        # A Balance belongs to the period it was entered in, whenever it is next saved
        if self.id is None and not self.carried_forward:
            reporting_period = session.entity.reporting_period
            self.reporting_period_id = reporting_period.id
        else:
            reporting_period = session.get(ReportingPeriod, self.reporting_period_id)

        self._check_period_open(session, reporting_period)

        account = session.get(Account, self.account_id)
        self.currency_id = account.currency_id
        # An existing Balance can still be saved, and closing a year carries every Account.
        if not self.carried_forward and (
            self.id is None or self.changed_fields(session, "account_id")
        ):
            session.get(Entity, self.entity_id).check_currency(
                session, self.currency_id, "a Balance"
            )
        # A Balance carried forward keeps the reporting currency amount it was given: the
        # Account's own, which includes exchange differences no single rate gives.
        if not self.carried_forward:
            self._convert(session)

        if not self.transaction_no:
            currency = session.get(Currency, self.currency_id)
            self.transaction_no = (
                f"{self.account_id}{currency.code}{reporting_period.calendar_year}"
            )

        if self.amount < 0:
            raise NegativeValueError(self.__class__.__name__)

        if account.account_type in [t.value for t in IncomeStatement.Accounts]:
            raise InvalidBalanceAccountError

        if self.transaction_type not in [t.value for t in Balance.BalanceTransactions]:

            raise InvalidBalanceTransactionError

        if (
            reporting_period.interval()["start"] < self.transaction_date
            and not session.entity.mid_year_balances
        ):
            raise InvalidBalanceDateError
