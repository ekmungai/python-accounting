# models/assignment.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents an matching between Transactions that have an opposite effect on an Account.

"""
import importlib
from decimal import Decimal
from datetime import datetime
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import ForeignKey, func, String, inspect, select
from python_accounting.mixins import IsolatingMixin
from python_accounting.models.base import amount_type, check_amount
from python_accounting.models import Account, Balance, Transaction, Base
from python_accounting.config import config
from python_accounting.exceptions import (
    UnassignableTransactionError,
    UnclearableTransactionError,
    NegativeValueError,
    SelfClearanceError,
    UnpostedAssignmentError,
    InvalidAssignmentAccountError,
    InvalidClearanceEntryTypeError,
    CompoundTransactionAssignmentError,
    InsufficientBalanceError,
    OverclearanceError,
    MixedAssignmentError,
    MissingExchangeDifferencesAccountError,
    InvalidExchangeDifferencesAccountError,
    InvalidAssignmentCurrencyError,
    PostedExchangeDifferenceError,
    ExchangeDifferenceDateError,
    MissingReportingPeriodError,
    CarriedForwardBalanceError,
    InvalidAssignmentAmountError,
    InvalidAssignmentDateError,
)
from python_accounting.utils.rounding import money_quantize

PENDING_EXCHANGE_DIFFERENCES = "pending_exchange_differences"
"""(str): The session.info key of the Assignments whose exchange difference is posted after
the flush that saves them."""


def _as_decimal(amount) -> Decimal:
    """Returns an amount as a Decimal, as SQLite may return a float."""
    return amount if isinstance(amount, Decimal) else Decimal(str(amount))


class Assignment(IsolatingMixin, Base):
    """Represents an assigment of a clearable type to an assignable Transaction."""

    clearables = [
        Transaction.TransactionType[t]
        for t in config.transactions["clearables"]["types"]
    ]
    """
    (`list` of `Transaction.TransactionType`): A list of Transaction Types
    that can be cleared by assignable Transactions.
    """

    assignables = [
        Transaction.TransactionType[t]
        for t in config.transactions["assignables"]["types"]
    ]
    """
    (`list` of `Transaction.TransactionType`): A list of Transaction Types
    that can have cleareable Transactions assigned to them.
    """

    assignment_date: Mapped[datetime] = mapped_column()
    """(datetime): The date of the Assignment."""
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("transaction.id"), nullable=True
    )
    """(int): The id of the assignable Transaction in the Assignment."""
    assigned_id: Mapped[int] = mapped_column()
    """(int): The id of the clearable Transaction|Balance in the Assignment."""
    assigned_type: Mapped[str] = mapped_column(String(255))
    """(str): The class name of the clearable Transaction|Balance in the Assignment."""
    assigned_no: Mapped[str] = mapped_column(String(255))
    """(str): The Transaction number of the clearable Transaction|Balance in the Assignment."""
    amount: Mapped[Decimal] = mapped_column(amount_type())
    """(Decimal): The amount of the Assignment."""
    exchange_difference_id: Mapped[int] = mapped_column(
        ForeignKey("transaction.id"), nullable=True
    )
    """(`int`, optional): The id of the Journal Entry that posted the Assignment's exchange
    difference, when the assigned and cleared Transactions have different rates."""

    # relationships
    transaction: Mapped["Transaction"] = relationship(foreign_keys=[transaction_id])
    """(Transaction): The assignable Transaction in the Assignment."""

    def __repr__(self) -> str:
        return f"""Assigning {self.assigned_no}
        to {self.transaction.transaction_no}
        on {self.assignment_date}
        for {self.amount}"""

    def assigned(self, session) -> Transaction:
        """
        Get the clearable Transaction|Balance assigned to this assigment's transaction.

        Args:
            session (Session): The accounting session to which the Assignment belongs.

        Returns:
            Transaction|Balance: The model cleared by this assignment.
        """
        module = (
            importlib.import_module("python_accounting.models")
            if self.assigned_type in [Transaction.__name__, Balance.__name__]
            else importlib.import_module("python_accounting.transactions")
        )
        return session.get(getattr(module, self.assigned_type), self.assigned_id)

    @staticmethod
    def _rate(document) -> Decimal:
        return Decimal(1 if document.exchange_rate is None else document.exchange_rate)

    @staticmethod
    def _rates_differ(transaction, assigned, account) -> bool:
        return Assignment._item_rate(assigned, account) != Assignment._rate(transaction)

    def _on_account(self, account_id):
        """The Assignments that clear something on an Account: that of their payment."""
        return Assignment.transaction_id.in_(
            select(Transaction.id).where(Transaction.account_id == account_id)
        )

    @staticmethod
    def _item_rate(document, account) -> Decimal:
        # What a foreign Journal Entry posts to an Account in the reporting Currency is an
        # open item in the reporting Currency.
        return Decimal(1) if account.sums_local() else Assignment._rate(document)

    def _local_portion(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self, document, others, local_total, total, rate
    ) -> Decimal:
        # The reporting currency value of the amount assigned, on one side of the pair.
        # It is the amount at the document's rate, except for the Assignment that uses
        # up the document: it takes what is left of the document's stored local amount,
        # so the rounding of the document's Ledger rows is cleared with it.
        reporting = document.entity.currency
        places = reporting.decimal_places if reporting else None
        amount = _as_decimal(self.amount)
        used = [_as_decimal(other.amount) for other in others]
        if sum(used) + amount != _as_decimal(total):
            return money_quantize(amount * rate, places)
        return _as_decimal(local_total) - sum(
            (money_quantize(other * rate, places) for other in used), Decimal(0)
        )

    def _difference(self, session, transaction, assigned) -> Decimal:
        # What the pair leaves on the Account in the reporting currency, debit positive:
        # the cleared amount's value at its own rate less its value at the payment's rate.
        account = transaction.account
        if not Assignment._rates_differ(transaction, assigned, account):
            return Decimal(0)
        posted = assigned.posted_to(session, account)
        others = session.query(Assignment).filter(
            Assignment.entity_id == self.entity_id
        )
        if self.id is not None:
            others = others.filter(Assignment.id != self.id)
        if isinstance(assigned, Balance):
            assigned_local = assigned.local_amount
        else:
            assigned_local = abs(assigned.contribution(session, account, local=True))
        cleared = self._local_portion(
            assigned,
            others.filter(Assignment.assigned_id == assigned.id)
            .filter(Assignment.assigned_type == assigned.__class__.__name__)
            .filter(self._on_account(account.id)),
            assigned_local,
            abs(posted),
            Assignment._item_rate(assigned, account),
        )
        paid = self._local_portion(
            transaction,
            others.filter(Assignment.transaction_id == transaction.id),
            abs(transaction.contribution(session, account, local=True)),
            transaction.amount,
            Assignment._rate(transaction),
        )
        sign = -1 if posted < 0 else 1
        return money_quantize(sign * (cleared - paid))

    def exchange_difference(self, session) -> Decimal:
        """
        The exchange difference of the Assignment, in the Entity's reporting Currency.

        The cleared Transaction or Balance was recorded at its own rate and the assigned
        Transaction at its rate, so the amount assigned is worth different amounts in the
        reporting Currency on each side. The difference is what the pair leaves on their
        Account in the reporting Currency once its amount in the Account's Currency is
        cleared (IAS 21.28 and ASC 830-20-35-1). It is posted to the Entity's exchange
        differences Account when the Assignment is saved.

        Each side is the amount assigned at that side's rate, except on the Assignment
        that uses up the cleared document or the payment: it takes what is left of that
        side's amount in the reporting Currency as posted, so once both are used up their
        Account clears in the reporting Currency exactly. When the rates are the same
        there is no difference.

        Args:
            session (Session): The accounting session to which the Assignment belongs.

        Returns:
            Decimal: The amount left on the Account, debit positive, rounded to 4 places.
            A positive amount on a Receivable is a loss, a negative one a gain.
        """
        return self._difference(
            session,
            session.get(Transaction, self.transaction_id),
            self.assigned(session),
        )

    @staticmethod
    def exchange_differences_account(session, entity):
        """
        The Account an Entity's exchange differences are posted to.

        Args:
            session (Session): The accounting session.
            entity (Entity): The Entity.

        Raises:
            MissingExchangeDifferencesAccountError: If the Entity has none.
            InvalidExchangeDifferencesAccountError: If it is not a Non Operating Revenue
                Account in the reporting Currency.

        Returns:
            Account: The Account.
        """
        if entity.exchange_differences_account_id is None:
            raise MissingExchangeDifferencesAccountError(entity.name)
        account = session.get(Account, entity.exchange_differences_account_id)
        if account is None:
            raise InvalidExchangeDifferencesAccountError("it was not found.")
        if account.account_type != Account.AccountType.NON_OPERATING_REVENUE:
            raise InvalidExchangeDifferencesAccountError(
                f"{account.name} is not a Non Operating Revenue Account."
            )
        if account.currency_id != entity.currency_id:
            raise InvalidExchangeDifferencesAccountError(
                f"{account.name} is not in the reporting currency."
            )
        return account

    def post_exchange_difference(self, session) -> None:
        """
        Posts the Assignment's exchange difference as a Journal Entry, if it has one.

        The Journal Entry is in the reporting Currency, dated on the Assignment date, and
        moves the difference from the Assignment's Account to the Entity's exchange
        differences Account, so the Account's balance in the reporting Currency clears
        with its balance in its own Currency. The session calls this after the flush that
        saves the Assignment, so callers need not. It flushes but does not commit.

        Args:
            session (Session): The accounting session to which the Assignment belongs.

        Returns:
            None
        """
        from python_accounting.utils.exchange_differences import (  # pylint: disable=import-outside-toplevel
            post_exchange_difference,
        )

        if self.exchange_difference_id is not None:
            return
        transaction = session.get(Transaction, self.transaction_id)
        difference = self._difference(session, transaction, self.assigned(session))
        if difference == 0:
            return
        journal = post_exchange_difference(
            session,
            account_id=transaction.account_id,
            # Clear what the pair leaves on the Account.
            adjustment=-difference,
            date=self.assignment_date,
            narration=(
                f"Exchange difference on {transaction.transaction_no} clearing "
                f"{self.assigned_no}"
            ),
        )
        self.exchange_difference_id = journal.id
        session.flush()

    def _validate_exchange_difference_date(self, session) -> None:
        # The difference is a Journal Entry dated on the Assignment date, so the date
        # must be one a Journal Entry can be recorded on. Checked here, before anything
        # is written, rather than when the Journal Entry is posted after the flush.
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            ReportingPeriod,
        )

        date = self.assignment_date
        try:
            period = ReportingPeriod.get_period(session, date)
        except MissingReportingPeriodError as error:
            year = ReportingPeriod.date_year(date, session.entity)
            raise ExchangeDifferenceDateError(
                date, f"there is no Reporting Period for {year}"
            ) from error
        if period.status == ReportingPeriod.Status.CLOSED:
            raise ExchangeDifferenceDateError(
                date, f"the Reporting Period for {period.calendar_year} is closed"
            )
        if date == period.interval()["start"]:
            raise ExchangeDifferenceDateError(
                date, "it is the exact start of the Reporting Period"
            )

    def _validate_exchange_difference(self, session, transaction, assigned) -> None:
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Entity,
        )

        account = session.get(Account, transaction.account_id)
        if transaction.currency_id != account.currency_id or (
            assigned.currency_id != account.currency_id and not account.sums_local()
        ):
            raise InvalidAssignmentCurrencyError

        if self.exchange_difference_id is not None:
            state = inspect(self)
            if any(
                state.attrs[name].history.has_changes()
                for name in ("amount", "transaction_id", "assigned_id", "assignment_date")
            ):
                raise PostedExchangeDifferenceError
            return

        if Assignment._rates_differ(transaction, assigned, account):
            Assignment.exchange_differences_account(
                session, session.get(Entity, self.entity_id)
            )
            self._validate_exchange_difference_date(session)
            pending = session.info.setdefault(PENDING_EXCHANGE_DIFFERENCES, [])
            if not any(row is self for row in pending):
                pending.append(self)

    def _validate_assignment_date(self, session, assigned) -> None:
        # An Assignment cannot clear a document before that document
        # exists, and cannot be dated into a closed period, where
        # the clearing would rewrite that period's outstanding
        # balances. It may be dated before the assigning payment:
        # the allocation date is independent of the payment's ledger
        # date, as the schedule tests record. The exchange
        # difference, when there is one, has its own stricter date
        # check, which runs first. The comparison is by calendar
        # day, so a receipt dated at midnight still clears an
        # invoice dated later that same day.
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            ReportingPeriod,
        )

        if self.assignment_date is None:
            raise InvalidAssignmentDateError("it is missing.")
        if self.assignment_date.date() < assigned.transaction_date.date():
            raise InvalidAssignmentDateError(
                "it is before the assigned Transaction's date."
            )
        try:
            period = ReportingPeriod.get_period(session, self.assignment_date)
        except MissingReportingPeriodError as error:
            raise InvalidAssignmentDateError(
                "there is no Reporting Period for it."
            ) from error
        if period.status == ReportingPeriod.Status.CLOSED:
            raise InvalidAssignmentDateError(
                f"the Reporting Period for {period.calendar_year} is closed."
            )

    def validate_delete(self, _) -> None:
        """
        Validates if the Assignment can be deleted.

        Raises:
            PostedExchangeDifferenceError: If its exchange difference has been posted.

        Returns:
            None
        """
        if self.exchange_difference_id is not None:
            raise PostedExchangeDifferenceError

    def validate(self, session) -> None:  # pylint: disable=too-many-branches,too-many-statements
        # pylint: disable=line-too-long
        """
        Validates the Assignment properties.

        Args:
            session (Session): The accounting session to which the Assignment belongs.

        Raises:
            ValueError: If the assignable Transaction or clearable Transaction|Balance could not be found.
            UnassignableTransactionError: If the assignable Transaction type is not one of the assignable types.
            UnclearableTransactionError: If the clearable Transaction type is not one of the clearable types.
            UnpostedAssignmentError: If either the assignable or clearable Transaction is not posted.
            InsufficientBalanceError: If the remaining balance in the assignable Transaction is less than the Assignment amount.
            OverclearanceError: If the Assignment amount is greater than the clearable Transaction|Balance uncleared amount.
            CompoundTransactionAssignmentError: If the assignable Journal Entry is a compound Transaction.
            SelfClearanceError: If the assignable and clearable Transaction of the Assignment is the same.
            InvalidAssignmentAccountError: If the clearable Transaction|Balance is not posted to the main Account of the assignable Transaction.
            MixedAssignmentError: If either an already Transaction is being cleared or an already cleared Transaction is being assigned.
            InvalidAssignmentCurrencyError: If either Transaction is in a currency other than its Account's.
            PostedExchangeDifferenceError: If the Assignment is changed after its exchange difference was posted.
            MissingExchangeDifferencesAccountError: If the Assignment has an exchange difference and the Entity has no Account for it.
            ExchangeDifferenceDateError: If the Assignment has an exchange difference and its date is one a Journal Entry cannot be recorded on.
            InvalidExchangeDifferencesAccountError: If the Entity's exchange differences Account cannot take it.
            FloatAmountError: If the Assignment amount is a float.
            CarriedForwardBalanceError: If the Balance is an Account's total carried forward, not an open item.

        Returns:
            None
        """
        # pylint: enable=line-too-long
        # L2: a float amount is rejected, as a float Line Item amount is.
        check_amount(self.amount, self.__class__.__name__, "amount")

        if self.amount < 0:
            raise NegativeValueError(self.__class__.__name__)

        if self.amount == 0:
            raise InvalidAssignmentAmountError

        transaction = session.get(Transaction, self.transaction_id)
        if not transaction:
            raise ValueError("The Assignment Transaction was not found")

        if transaction.transaction_type not in Assignment.assignables:
            raise UnassignableTransactionError(
                transaction.__class__.__name__, Assignment.assignables
            )

        if self.assigned_type == Balance.__name__:
            assigned = session.get(Balance, self.assigned_id)
            if not assigned:
                raise ValueError("The Assigned Balance was not found")
            if assigned.carried_forward:
                raise CarriedForwardBalanceError
        else:
            assigned = session.get(Transaction, self.assigned_id)
            if not assigned:
                raise ValueError("The Assigned Transaction was not found")
            if assigned.transaction_type not in Assignment.clearables:
                raise UnclearableTransactionError(
                    assigned.__class__.__name__, Assignment.clearables
                )
        self.assigned_no = assigned.transaction_no
        if not transaction.is_posted or not assigned.is_posted:
            raise UnpostedAssignmentError

        pending = {
            row.id: row
            for row in session.dirty
            if isinstance(row, Assignment) and row.id is not None
        }
        if self.id is not None:
            pending[self.id] = self
        # Assignments deleted in the same flush are still stored, but no longer count.
        excluded = list(pending) + [
            row.id
            for row in session.deleted
            if isinstance(row, Assignment) and row.id is not None
        ]

        # What the assigned document posted to the payment's Account is what can be cleared.
        # It is None if that is nothing, which is refused below.
        posted = assigned.posted_to(
            session, session.get(Account, transaction.account_id)
        )
        # A Journal Entry can be open on several Accounts, and each is cleared on its own.
        on_account = self._on_account(transaction.account_id)

        # No assigned_type filter is needed: Balances and Transactions take their ids
        # from the shared recyclable table, so an assigned_id names only one record.
        transaction_assignments = session.query(  # pylint: disable=not-callable
            func.sum(Assignment.amount)
        ).filter(Assignment.transaction_id == transaction.id)
        cleared_assignments = session.query(  # pylint: disable=not-callable
            func.sum(Assignment.amount)
        ).filter(Assignment.assigned_id == assigned.id, on_account)
        if excluded:
            transaction_assignments = transaction_assignments.filter(
                Assignment.id.notin_(excluded)
            )
            cleared_assignments = cleared_assignments.filter(
                Assignment.id.notin_(excluded)
            )

        pending_transaction = sum(
            (
                _as_decimal(row.amount)
                for row in pending.values()
                if row.transaction_id == transaction.id
            ),
            Decimal(0),
        )
        pending_cleared = sum(
            (
                _as_decimal(row.amount)
                for row in pending.values()
                if row.assigned_id == assigned.id
                and (
                    row.transaction_id == transaction.id
                    or session.get(Transaction, row.transaction_id).account_id
                    == transaction.account_id
                )
            ),
            Decimal(0),
        )
        if self.id is None:
            pending_transaction += _as_decimal(self.amount)
            pending_cleared += _as_decimal(self.amount)

        if _as_decimal(
            transaction_assignments.scalar() or 0
        ) + pending_transaction > _as_decimal(transaction.amount):
            raise InsufficientBalanceError(
                transaction.__class__.__name__, self.amount, assigned.__class__.__name__
            )

        if _as_decimal(
            cleared_assignments.scalar() or 0
        ) + pending_cleared > _as_decimal(
            assigned.amount if posted is None else abs(posted)
        ):
            raise OverclearanceError(assigned.__class__.__name__)

        if transaction.compound:
            raise CompoundTransactionAssignmentError

        if self.transaction_id == self.assigned_id and isinstance(
            assigned, Transaction
        ):
            raise SelfClearanceError

        if posted is None:
            raise InvalidAssignmentAccountError

        if transaction.credited == (posted < 0):
            raise InvalidClearanceEntryTypeError(
                Balance.BalanceType.CREDIT
                if transaction.credited
                else Balance.BalanceType.DEBIT
            )

        query = session.query(
            func.count(Assignment.id)  # pylint: disable=not-callable
        ).filter(Assignment.entity_id == self.entity_id)

        if (
            query.filter(
                Assignment.assigned_id == self.transaction_id, on_account
            ).scalar()
            > 0
        ):
            raise MixedAssignmentError("Cleared", "Assigned")

        if (
            query.filter(
                Assignment.transaction_id == self.assigned_id, on_account
            ).scalar()
            > 0
            and assigned.transaction_type in Assignment.assignables
        ):
            raise MixedAssignmentError(
                "Assigned",
                "Cleared",
            )

        self._validate_exchange_difference(session, transaction, assigned)
        self._validate_assignment_date(session, assigned)
