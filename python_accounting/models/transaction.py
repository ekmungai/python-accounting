# models/transaction.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents a financial Transaction.

"""
from typing import List, Set
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from sqlalchemy import (
    String,
    ForeignKey,
    Enum,
    Boolean,
    func,
    UniqueConstraint,
    inspect,
    select,
    update,
)
from python_accounting.mixins import IsolatingMixin
from python_accounting.config import config
from python_accounting.exceptions import (
    InvalidTransactionDateError,
    ClosedReportingPeriodError,
    AdjustingReportingPeriodError,
    RedundantTransactionError,
    MissingLineItemError,
    PostedTransactionError,
    InvalidTransactionTypeError,
    InvalidExchangeRateError,
    InvalidTransactionFieldError,
    TransactionCurrencyError,
    UnavailableAccountError,
)
from python_accounting.models.base import amount_type, check_amount, rate_type
from python_accounting.models import Recyclable, Account, ReportingPeriod, LineItem


class Transaction(IsolatingMixin, Recyclable):
    """Represents a Transaction in the sense of an original source document."""

    # Transaction types
    TransactionType = StrEnum(
        "TransactionType",
        {k: v["label"] for k, v in config.transactions["types"].items()},
    )
    """(StrEnum): Transaction Types representing standard source document Transactions."""

    __table_args__ = (UniqueConstraint("transaction_no", "entity_id"),)
    __tablename__ = "transaction"
    __mapper_args__ = {
        "polymorphic_identity": "Transaction",
    }

    id: Mapped[int] = mapped_column(ForeignKey("recyclable.id"), primary_key=True)
    """(int): The primary key of the Transaction database record."""
    transaction_date: Mapped[datetime] = mapped_column()
    """(datetime): The date of the Transaction."""
    transaction_no: Mapped[str] = mapped_column(String(255), nullable=True)
    """(str): Serially generated indentifier for the Transaction"""
    transaction_type: Mapped[StrEnum] = mapped_column(Enum(TransactionType))
    """(TransactionType): The Transaction type of the Transaction."""
    narration: Mapped[str] = mapped_column(String(1000))
    """(str): A short description of the purpose of the Transaction."""
    reference: Mapped[str] = mapped_column(String(255), nullable=True)
    """(`str`, optional): Identifying information about the Transaction."""
    main_account_amount: Mapped[Decimal] = mapped_column(
        amount_type(), default=0
    )
    """
    (`Decimal`, optional): The amount to be posted to the Transaction
    main Account. Only applies to compound (Journal Entry) Transactions.
    """
    credited: Mapped[bool] = mapped_column(Boolean, default=True)
    """
    (`bool`, optional): Determines whether the Transaction amount will
    be posted to the credit side of the main Account. Defaults to True.
    """
    compound: Mapped[bool] = mapped_column(Boolean, default=False)
    """
    (`bool`, optional): Determines whether the (Journal Entry) Transaction amount
    can have Line Items on both sides of the double entry.
    """
    currency_id: Mapped[int] = mapped_column(ForeignKey("currency.id"))
    """(int): The id of the Currency associated with the Transaction: its main Account's
    Currency, or, for a Journal Entry, the Entity's reporting Currency if it is set to it,
    which changes only the reporting Currency balance of its main Account. Its Line Items
    must then be on Accounts in the reporting Currency."""
    exchange_rate: Mapped[Decimal] = mapped_column(rate_type(), nullable=True)
    """
    (`Decimal`, optional): Reporting Currency units per one unit of the Transaction's
    Currency. 1 when the Transaction is in the Entity's reporting Currency. Otherwise, when
    it is not set, it is the Exchange Rate in force on the Transaction date, fixed when the
    Transaction is posted. It is copied, so later changes to the Exchange Rates do not
    change a posted Transaction.
    """
    decimal_places: Mapped[int] = mapped_column(nullable=True)
    """
    (`int`, optional): The decimal places the posted amounts were rounded to: those of the
    Currency when the Transaction was posted, or 4 if it had none set. It is copied, so
    setting them on the Currency later does not change a posted Transaction.
    """
    reverses_id: Mapped[int] = mapped_column(
        ForeignKey("transaction.id"), nullable=True, unique=True
    )
    """(`int`, optional): The id of the posted Transaction that this Journal Entry reverses.
    Set by `reverse`, and unique, so a Transaction is reversed at most once."""
    main_account_credited = None
    """(`bool`, optional): The side of the main Account that Transactions of the class post
    to, or None where each one sets its own, as a Journal Entry does."""
    _posting = False  # set while the session's User is recorded as the one posting
    created_by_id: Mapped[int] = mapped_column(ForeignKey("user.id"), nullable=True)
    """(`int`, optional): The id of the User of the session that recorded the Transaction."""
    posted_by_id: Mapped[int] = mapped_column(ForeignKey("user.id"), nullable=True)
    """(`int`, optional): The id of the User of the session that posted the Transaction."""
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"))
    """(int): The id of the Account model to which Transaction amounts are to be posted."""

    # relationships
    currency: Mapped["Currency"] = relationship(foreign_keys=[currency_id])
    """(Currency): The Currency associated with the Transaction."""
    account: Mapped["Account"] = relationship(foreign_keys=[account_id])
    """(Account): The Account model to which Transaction amounts are to be posted."""
    created_by: Mapped["User"] = relationship(foreign_keys=[created_by_id])
    """(`User`, optional): The User of the session that recorded the Transaction."""
    posted_by: Mapped["User"] = relationship(foreign_keys=[posted_by_id])
    """(`User`, optional): The User of the session that posted the Transaction."""
    line_items: Mapped[Set["LineItem"]] = relationship(
        back_populates="transaction",
        primaryjoin="Transaction.id==LineItem.transaction_id",
    )
    """(Set): The Line Items models associated with the Transaction."""
    ledgers: Mapped[List["Ledger"]] = relationship(
        back_populates="transaction",
        primaryjoin="Transaction.id==Ledger.transaction_id",
    )
    """(list): The Ledger models associated with the Transaction."""

    @validates("line_items", include_removes=True)
    def validate_line_items(self, _, line_item, is_remove):
        # pylint: disable=line-too-long
        """
        Validates adding or removing of Transaction Line Items.

        Raises:
            PostedTransactionError: If the Transaction is posted and Line Items are added or removed from it.
            ValueError: If the unsaved Line Item are added or removed from the Transaction.
        """
        # pylint: enable=line-too-long
        if hasattr(self, "_validate_subclass_line_items"):
            self._validate_subclass_line_items(line_item)

        if self.is_posted:
            raise PostedTransactionError(
                f"Cannot {'Remove' if is_remove else 'Add'} Line Items from a Posted Transaction."
            )

        if line_item.id is None:
            raise ValueError(
                "Line Item must be persisted to be added to the Transaction."
            )

        if not self.compound and line_item.credited == self.credited:
            line_item.credited = not self.credited
        return line_item

    @validates("ledgers", include_removes=True)
    def validate_ledgers(self, key, ledger, is_remove):
        """
        Validates adding or removing of Transaction Ledgers

        Raises:
            ValueError: If the Transaction Ledgers are manually added or removed.
        """
        raise ValueError(
            f"Transaction ledgers cannot be {'Removed' if is_remove else 'Added'} manually."
        )

    def current_line_items(self) -> list:
        """
        The Line Items that count towards the Transaction, leaving out deleted ones.

        `line_items` still holds a deleted Line Item, as loading a relationship doesn't
        leave out deleted records. One that was posted is kept, so that the amount
        of a posted Transaction stays what its Ledgers say.

        Returns:
            list: The Line Items to add up and to post.
        """
        return [
            line_item
            for line_item in self.line_items
            if (line_item.deleted_at is None and line_item.destroyed_at is None)
            or line_item.ledgers
        ]

    @property
    def _places(self) -> int:
        """The decimal places to round to, None for the default of 4."""
        if self.is_posted or self.reverses_id is not None:
            return self.decimal_places
        return self.currency.decimal_places if self.currency else None

    def line_amount(self, line_item) -> Decimal:
        """
        The amount a Line Item posts, without tax: its amount times its quantity, rounded
        to the decimal places of the Transaction's Currency if they are set.

        Args:
            line_item (LineItem): A Line Item of the Transaction.

        Returns:
            Decimal: The amount.
        """
        return self._round(line_item.amount * line_item.quantity)

    def _round(self, amount) -> Decimal:
        from python_accounting.utils.rounding import (  # pylint: disable=import-outside-toplevel
            money_quantize,
        )

        places = self._places
        return amount if places is None else money_quantize(amount, places)

    def _line_tax_amounts(self) -> tuple:
        """
        The quantized tax total and per-line tax amounts for this Transaction.

        Tax on every line is computed inside the explicit tax context and
        quantized to the configured scale with ROUND_HALF_UP (see
        python_accounting.utils.rounding.line_tax_amounts), so the summary
        here and the tax ledgers posted by Ledger._post_simple use the same
        amounts and the lines sum exactly to the total.
        """
        from python_accounting.utils.rounding import (  # pylint: disable=import-outside-toplevel
            line_tax_amounts_for_items,
        )

        lines = self.current_line_items()
        return line_tax_amounts_for_items(lines, self._places), lines

    @property
    def tax(self) -> dict:
        """
        The taxes that have been applied to the transaction.
            - taxes (dict): The taxes applied to the Transaction and their amounts.
            - amount (str): The total tax applied to the Transaction.
        """
        (total, amounts), lines = self._line_tax_amounts()
        if not any(line_item.tax_id for line_item in lines):
            return {"total": Decimal(0), "taxes": {}}
        taxes = {}
        for line_item, amount in zip(lines, amounts):
            if not line_item.tax_id:
                continue
            if (
                line_item.tax.code
                in taxes.keys()  # pylint: disable=consider-iterating-dictionary
            ):
                taxes[line_item.tax.code]["amount"] += amount
            else:
                # L4: the rate string is formatted from a Decimal in both
                # cases, pinned to two decimal places. An int rate of 10
                # used to render as "10%" while the same rate loaded from
                # the database as Decimal rendered as "10.00%". The
                # rounding is the existing round() rendering, unchanged:
                # only the Decimal conversion is new, so a half-way rate
                # such as 0.025 still renders exactly as before.
                taxes.update(
                    {
                        line_item.tax.code: {
                            "name": line_item.tax.name,
                            "rate": f"{round(Decimal(line_item.tax.rate), 2)}%",
                            "amount": amount,
                        }
                    }
                )
        return {"total": total, "taxes": taxes}

    @property
    def is_posted(self) -> bool:
        """Check if the Transaction has been posted to the ledger"""
        return len(self.ledgers) > 0

    @property
    def amount(self) -> Decimal:
        """The amount of the Transaction."""
        from python_accounting.utils.rounding import (  # pylint: disable=import-outside-toplevel
            money_quantize,
        )

        (_, amounts), lines = self._line_tax_amounts()
        if not lines:
            # No line items: Decimal(0), matching the Decimal annotation
            # (L3). The old int 0 forced callers doing Decimal-only
            # operations on the result to special-case it.
            return Decimal(0)
        tax_by_line = {id(line): amount for line, amount in zip(lines, amounts)}
        return money_quantize(
            sum(
                self.line_amount(l)
                + (
                    tax_by_line[id(l)]
                    if l.tax_id and not l.tax_inclusive
                    else 0
                )
                for l in lines
                if l.credited != self.credited
            )
        )

    def __repr__(self) -> str:
        return f"{self.account} <{self.transaction_no}>: {self.amount}"

    def _get_main_account(self, session) -> Account:
        account = session.get(Account, self.account_id)
        if not account:
            raise ValueError("The main Account is required")
        return account

    def _transaction_no(self, session, transaction_type, reporting_period) -> str:
        # Numbers run per prefix and Reporting Period, e.g. JN01/0001, and are unique per
        # Entity. The next one follows the highest number in use rather than a count of
        # Transactions, so a Transaction numbered by hand or moved to another date can't make
        # the count land on a number that is already taken. The Entity is locked by the
        # session's before_flush listener, and the read is a locking read, so it sees every
        # committed number even under MySQL's REPEATABLE READ snapshot (#58).
        prefix = config.transactions["types"][transaction_type.name][
            "transaction_no_prefix"
        ]
        period_prefix = f"{prefix}{reporting_period.period_count:02}/"
        numbers = session.scalars(
            select(Transaction.transaction_no)
            .where(Transaction.entity_id == self.entity_id)
            .where(Transaction.transaction_no.startswith(period_prefix, autoescape=True))
            .order_by(
                func.length(Transaction.transaction_no).desc(),  # pylint: disable=not-callable
                Transaction.transaction_no.desc(),
            )
            .limit(20)
            .with_for_update(read=True)
            .execution_options(include_deleted=True)
        )
        last = next(
            (
                int(number[len(period_prefix) :])
                for number in numbers
                if number[len(period_prefix) :].isdigit()
            ),
            0,
        )
        return f"{period_prefix}{last + getattr(self, 'session_index', 1):04}"

    def is_secure(self, session) -> bool:
        """Verify that the Transaction's Ledgers have not been tampered with.

        An unposted Transaction has no Ledgers and reports False:
        there is nothing to verify, so it cannot be called secure.

        The Ledgers are queried from the database with the session's
        Entity isolation ignored, so a Transaction fetched for
        another Entity is checked on its own Ledgers; the soft-delete
        filter still applies, as it does to the relationship.

        This is a per-Transaction check: it only sees the Ledgers
        still attached to this Transaction. A Ledger whose
        ``transaction_id`` was changed drops out of this check, so
        a whole-Entity check is ``verify_ledger`` in
        ``python_accounting.utils.ledger_verification``.
        """
        # Local import: Ledger is defined after Transaction in
        # models/__init__.py, so a module-level import is circular.
        from python_accounting.models import Ledger  # pylint: disable=import-outside-toplevel

        ledgers = session.scalars(
            select(Ledger)
            .where(Ledger.transaction_id == self.id)
            .execution_options(ignore_isolation=True)
        ).all()
        return bool(ledgers) and all(
            ledger.hash == ledger.get_hash(session.connection())
            for ledger in ledgers
        )

    def _check_not_posted(self, session) -> None:
        # Reads the database rather than is_posted, whose Ledgers may have been loaded
        # before the Transaction was posted. The Transaction's row is locked first, so that
        # of two sessions posting it at once the second waits, then finds the Ledgers of the
        # first. As with the Entity lock (see EventListenersMixin._lock_entities), the lock
        # is a no-op UPDATE, so that under PostgreSQL's REPEATABLE READ the second fails
        # instead of checking an older snapshot, and the check is a locking read for MySQL's.
        from python_accounting.models import Ledger  # pylint: disable=import-outside-toplevel

        table = Transaction.__table__
        session.connection().execute(
            update(table)
            .where(table.c.id == self.id)
            .values(transaction_no=table.c.transaction_no)
        )
        posted = session.scalars(
            select(Ledger.id)
            .where(Ledger.transaction_id == self.id)
            .limit(1)
            .with_for_update(read=True)
            .execution_options(ignore_isolation=True)
        ).first()
        if posted is not None:
            raise PostedTransactionError("A Transaction can only be posted once.")

    def _record_user(self, session, relation: str, user_id) -> None:
        # Sets the id, and the relationship too if it was set by hand: the flush would
        # otherwise copy its User's id over the one set here.
        from python_accounting.models import User  # pylint: disable=import-outside-toplevel

        setattr(self, f"{relation}_id", user_id)
        if inspect(self).attrs[relation].history.has_changes():
            user = None
            if user_id is not None:
                with session.no_autoflush:
                    user = session.scalar(
                        select(User)
                        .where(User.id == user_id)
                        .execution_options(ignore_isolation=True)
                    )
            setattr(self, relation, user)

    def record_poster(self, session) -> None:
        """
        Records the session's User as the one posting the Transaction, and flushes. Called
        by posting and reversing, just before the Ledgers are written.

        Args:
            session (Session): The accounting session to which the Transaction belongs.

        Returns:
            None
        """
        self._posting = True
        try:
            self.posted_by_id = session.user_id
            session.flush()
        finally:
            self._posting = False

    def _check_period_not_closing(self, session) -> None:
        # Validation saw the Reporting Period as this session knows it, which another
        # session may be closing, or have closed since it was loaded. The status is read
        # again with a shared lock on the period's row. Closing a period locks that row
        # first (see YearEnd.close), so this waits for a closing under way and then finds
        # the period closed, and a closing waits for the postings under way and then
        # counts them. Postings do not wait for each other.
        period = ReportingPeriod.get_period(session, self.transaction_date)
        table = ReportingPeriod.__table__
        status = (
            session.connection()
            .execute(
                select(table.c.status)
                .where(table.c.id == period.id)
                .with_for_update(read=True)
            )
            .scalar()
        )
        if status == ReportingPeriod.Status.CLOSED:
            raise ClosedReportingPeriodError(period)

    def post(self, session) -> None:
        """
        Posts the Transaction to the Ledger.

        Args:
            session (Session): The accounting session to which the Reporting Period
                 belongs.

        Raises:
            MissingLineItemError: If the Transaction has no Line Items.
            PostedTransactionError: If the Transaction is already posted.

        Returns:
            None
        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Currency,
            Entity,
            ExchangeRate,
            Ledger,
        )

        if self.id is None and not self.line_items:
            raise MissingLineItemError

        session.flush()
        # A Line Item can name its Transaction, Account or Tax by id. What was loaded
        # before is read again, so that what is checked is what is posted.
        session.expire(self, ["line_items"])
        for line_item in self.line_items:
            session.expire(line_item, ["account", "tax"])
        if not self.current_line_items():
            raise MissingLineItemError
        self._check_not_posted(session)
        # The flush validates only what has changed. The Reporting Period may have closed,
        # or a Line Item changed, since the Transaction was last saved.
        self.validate(session)
        self._check_period_not_closing(session)
        if self.reverses_id is None:
            self.decimal_places = session.get(Currency, self.currency_id).decimal_places
        if self.exchange_rate is None:
            self.exchange_rate = ExchangeRate.get_rate(
                session,
                session.get(Entity, self.entity_id),
                self.currency_id,
                self.transaction_date,
            )
        self.record_poster(session)
        Ledger.post(session, self)

    def reverse(self, session, date: datetime, narration: str = None) -> "Transaction":
        """
        Corrects the posted Transaction by posting a Journal Entry that undoes it.

        Every Ledger is posted again on the opposite side, with the same Accounts, Tax,
        amount and exchange rate, so each Account is left as if the Transaction had not been
        made. An invoice, bill, receipt or payment is also cleared against the reversal, so
        that neither stays outstanding. Post the corrected Transaction afterwards. Flushes
        but does not commit.

        Args:
            session (Session): The accounting session to which the Transaction belongs.
            date (datetime): The date of the reversal, in a Reporting Period that takes
                Journal Entries and not before the Transaction.
            narration (`str`, optional): The narration of the reversal. Defaults to one
                naming the Transaction.

        Raises:
            ReversalError: If the Transaction is not posted, is already reversed, is part of
                an Assignment, or is dated after the reversal.

        Returns:
            JournalEntry: The posted reversal.
        """
        from python_accounting.utils.reversal import (  # pylint: disable=import-outside-toplevel
            reverse_transaction,
        )

        return reverse_transaction(session, self, date, narration)

    def contribution(self, session, account: Account, local: bool = False) -> Decimal:
        """
        Gets the amount contributed by the account to the transaction total.

        Args:
            session (Session): The accounting session to which the Reporting Period
                 belongs.
            account (Account): The Account who's contribution is to be found.
            local (bool): Whether to give the amount in the Entity's reporting Currency
                instead of the Transaction's Currency. Defaults to False.

        Returns:
            Decimal: The amount posted to the Account by the Transaction.
        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Balance,
            Ledger,
        )

        query = (
            session.query(Ledger.amount_sum(local))
            .filter(Ledger.entity_id == self.entity_id)
            .filter(Ledger.transaction_id == self.id)
            .filter(Ledger.post_account_id == account.id)
        )
        if not local:
            query = query.filter(Ledger.currency_id == self.currency_id)
        return (
            query.filter(Ledger.entry_type == Balance.BalanceType.DEBIT).scalar()
            or 0
        ) - (
            query.filter(Ledger.entry_type == Balance.BalanceType.CREDIT).scalar()
            or 0
        )

    def validate(self, session) -> None:
        """
        Validates the Transaction properties.

        Args:
            session (Session): The accounting session to which the Balance belongs.

        Raises:
            PostedTransactionError: If Transaction is already posted.
            ClosedReportingPeriodError: If the Transaction date is with a Reporting Period
                in the CLOSED status.
            AdjustingReportingPeriodError: If the Transaction date is with a Reporting Period
                in the ADJUSTING status and is not a Journal Entry.
            InvalidTransactionDateError: If the Transaction date is exactly the beginning of
                the Reporting Period.
            InvalidTransactionTypeError: If the Transaction type is being modified.
            RedundantTransactionError: If the Transaction main Account is also one of its
                Line Items Accounts.
            UnavailableAccountError: If the Account or Tax of a Line Item belongs to another
                Entity or is deleted.
            InvalidTransactionFieldError: If the type, the side of the main Account or
                compound is not that of the Transaction's class.
            ForeignCurrencyError: If the Transaction is in a foreign Currency and the
                Entity is not multi-currency.

        Returns:
            None
        """

        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Entity,
        )

        if self.is_posted:
            raise PostedTransactionError("A Posted Transaction cannot be modified.")

        # Always those of the session, whatever the Transaction was given.
        self._record_user(
            session,
            "created_by",
            (
                session.user_id
                if self.id is None
                else self.stored_value(session, "created_by_id")
            ),
        )
        # Not posted yet, or it would have been refused above
        self._record_user(
            session, "posted_by", session.user_id if self._posting else None
        )
        self._check_fixed_fields()
        account = self._get_main_account(session)

        reporting_period = ReportingPeriod.get_period(
            session,
            self.transaction_date,
        )
        if not self._in_reporting_currency(session):
            self.currency_id = account.currency_id
        self._check_exchange_rate(session)
        if self.reverses_id is None:
            # What was posted can always be undone.
            session.get(Entity, self.entity_id).check_currency(
                session, self.currency_id, "a Transaction"
            )

        if reporting_period.status == ReportingPeriod.Status.CLOSED:
            raise ClosedReportingPeriodError(reporting_period)

        if (
            reporting_period.status == ReportingPeriod.Status.ADJUSTING
            and self.transaction_type != Transaction.TransactionType.JOURNAL_ENTRY
        ):
            raise AdjustingReportingPeriodError(reporting_period)

        if (
            self.transaction_date
            and self.transaction_date == reporting_period.interval()["start"]
        ):
            raise InvalidTransactionDateError

        if self.id and len(inspect(self).attrs.transaction_type.history.deleted) > 0:
            raise InvalidTransactionTypeError

        if not self.transaction_no:
            self.transaction_no = self._transaction_no(
                session, self.transaction_type, reporting_period
            )

        for line_item in self.current_line_items():
            if line_item.account_id == self.account_id:
                raise RedundantTransactionError(line_item)
        self._check_line_items(session)
        self._check_currencies(session)

    def _in_reporting_currency(self, session) -> bool:
        """Whether this is a Journal Entry set in the reporting Currency.

        A Transaction is in its main Account's Currency, except a Journal Entry given
        the Entity's reporting Currency: it changes only the reporting Currency balance
        of its main Account, as an exchange difference does, whatever that Account's own
        Currency. Its Line Items must be on Accounts in the reporting Currency.
        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Entity,
        )

        if self.transaction_type != Transaction.TransactionType.JOURNAL_ENTRY:
            return False
        reporting = session.get(Entity, self.entity_id).currency_id
        return reporting is not None and self.currency_id == reporting

    def _check_exchange_rate(self, session) -> None:
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Entity,
        )

        # L2: a float rate is rejected, as a float Tax rate is, rather
        # than carrying its binary expansion into converted amounts.
        check_amount(self.exchange_rate, self.__class__.__name__, "exchange_rate")

        entity = session.get(Entity, self.entity_id)
        if entity.currency_id is None or self.currency_id == entity.currency_id:
            # The rate is fixed at posting (to 1 here), not stored now: the main
            # Account may still change to a foreign one before the Transaction is posted.
            if self.exchange_rate is not None and Decimal(self.exchange_rate) != 1:
                raise InvalidExchangeRateError(
                    "a Transaction in the reporting currency has a rate of 1."
                )
        elif self.exchange_rate is not None and Decimal(self.exchange_rate) <= 0:
            raise InvalidExchangeRateError("the rate must be greater than 0.")

    def _check_fixed_fields(self) -> None:
        """The type and side are those of the class, whatever its keywords or a later change."""
        identity = inspect(type(self)).polymorphic_identity
        fixed = {"compound": False} if self.main_account_credited is not None else {}
        if self.main_account_credited is not None:
            fixed["credited"] = self.main_account_credited
        if isinstance(identity, Transaction.TransactionType):
            fixed["transaction_type"] = identity
        for field, value in fixed.items():
            # None is not set yet, and takes the default.
            if getattr(self, field) not in (None, value):
                raise InvalidTransactionFieldError(
                    self.__class__.__name__, field, value
                )

    def _check_line_items(self, session) -> None:
        """Every Line Item is on an Account, and with a Tax, of the Transaction's Entity."""
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Tax,
        )

        def check(model, ids):
            ids = {id_ for id_ in ids if id_ is not None}
            if not ids:
                return
            available = session.scalars(
                select(model.id)
                .where(model.id.in_(ids))
                .where(model.entity_id == self.entity_id)
                .execution_options(ignore_isolation=True)
            )
            if missing := ids.difference(available):
                raise UnavailableAccountError(model.__name__, sorted(missing))

        lines = self.current_line_items()
        check(Account, [line_item.account_id for line_item in lines])
        check(Tax, [line_item.tax_id for line_item in lines])

        # As when it is added to line_items, for one that named its Transaction by id or
        # was changed since.
        for line_item in lines:
            if hasattr(self, "_validate_subclass_line_items"):
                self._validate_subclass_line_items(line_item)
            if not self.compound and line_item.credited == self.credited:
                line_item.credited = not self.credited

    def _check_currencies(self, session) -> None:
        """Every Line Item and tax Account is in the Transaction's Currency or the Entity's.

        An Account's balance in its own Currency adds the Ledger amounts posted in that
        Currency, and its balance in the reporting Currency adds every Ledger's amount in
        the reporting Currency. An Account in a third Currency would get amounts that count
        towards neither, so it is refused. Entities with no reporting Currency are not
        checked, as before.
        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Currency,
            Entity,
        )

        entity = session.get(Entity, self.entity_id)
        if entity.currency_id is None:
            return
        allowed = {self.currency_id, entity.currency_id}
        for line_item in self.current_line_items():
            accounts = [session.get(Account, line_item.account_id)]
            if line_item.tax_id:
                accounts.append(session.get(Account, line_item.tax.account_id))
            for account in accounts:
                if account is not None and account.currency_id not in allowed:
                    raise TransactionCurrencyError(
                        account.name,
                        session.get(Currency, account.currency_id).code,
                        sorted(session.get(Currency, c).code for c in allowed),
                    )

    def validate_delete(self, _) -> None:
        """
        Validates if the Transaction can be deleted.

        Args:
            session (Session): The accounting session to which the Balance belongs.

        Raises:
            PostedTransactionError: If Transaction is already posted.

        Returns:
            None
        """

        if self.is_posted:
            raise PostedTransactionError("A Posted Transaction cannot be deleted.")
