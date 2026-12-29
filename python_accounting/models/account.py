# models/account.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents an Account, the basic unit of accounting that groups the transactions of an Entity.
"""
import warnings
from collections import defaultdict
from decimal import Decimal
from datetime import datetime
from enum import StrEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship, aliased
from sqlalchemy import String, ForeignKey, Enum, case, func, inspect, select, or_, exc
from python_accounting.models.recyclable import Recyclable
from python_accounting.models.reporting_period import ReportingPeriod
from python_accounting.mixins import IsolatingMixin
from python_accounting.config import config
from python_accounting.exceptions import (
    InvalidCategoryAccountTypeError,
    InvalidAccountTypeError,
    HangingTransactionsError,
    PostedRecordError,
    MixedCurrencyError,
    ForeignCurrencyAccountError,
    InvalidStatementCategoryError,
    InvalidCategoryError,
)
from python_accounting.utils.dates import get_dates
from python_accounting.utils.rounding import money_quantize

account_type_enum = StrEnum(
    "AccountType", {k: v["label"] for k, v in config.accounts["types"].items()}
)


statement_category_enum = StrEnum(
    "StatementCategory", dict(config.accounts["statement_categories"])
)


class Account(IsolatingMixin, Recyclable):
    """Represents an account which groups related Transactions."""

    # Chart of Accounts types
    AccountType = account_type_enum
    """(StrEnum): The account types used by the report sections, which
    present the primary financial statements consistent with US GAAP
    (ASC 205, 210, 220, 230, 505) and IFRS (IAS 1, IAS 7); see
    docs/presentation_mapping.md."""

    StatementCategory = statement_category_enum
    """(StrEnum): The categories of IFRS 18 for income and expenses, and the two parts of
    other comprehensive income."""

    # Account Types that can be used in Purchasing Transactions
    purchasables = [
        account_type_enum[t] for t in config.accounts["purchasables"]["types"]
    ]
    """
    (`list` of `Account.AccountType`): A list of Account
    Types that can be used in purchasing Transactions.
    """

    __mapper_args__ = {"polymorphic_identity": "Account"}

    id: Mapped[int] = mapped_column(ForeignKey("recyclable.id"), primary_key=True)
    """(int): The primary key of the Account database record."""
    name: Mapped[str] = mapped_column(String(255))
    """(str): The label of the Account."""
    description: Mapped[str] = mapped_column(String(1000), nullable=True)
    """(`str`, optional): A narration of the purpose of the Account."""
    account_code: Mapped[int] = mapped_column()
    """(int): A serially generated code based on the type of the Account."""
    account_type: Mapped[StrEnum] = mapped_column(Enum(AccountType))
    """(AccountType): The type of the Account."""
    currency_id: Mapped[int] = mapped_column(ForeignKey("currency.id"))
    """(int): The id of the Currency model associated with the Account."""
    monetary: Mapped[bool] = mapped_column(nullable=True)
    """
    (`bool`, optional): Whether the Account holds monetary items, which are retranslated
    at the closing rate when it is in a foreign Currency (IAS 21.23). None, the default,
    takes it from the Account type: see `[accounts.monetary]` in config.toml.
    """
    statement_category: Mapped[StrEnum] = mapped_column(
        Enum(StatementCategory, native_enum=False, length=50), nullable=True
    )
    """
    (`StatementCategory`, optional): Where the statements of IFRS 18 present the Account. An
    income statement Account is operating unless it says otherwise (IFRS 18.52): set
    INVESTING for interest received, FINANCING for interest on loans, INCOME_TAXES for income
    tax. An Equity Account that holds other comprehensive income, such as a revaluation
    surplus, has one of the two OCI categories. It only affects presentation, so it can be
    changed at any time.
    """
    category_id: Mapped[int] = mapped_column(ForeignKey("category.id"), nullable=True)
    """(`int`, optional): The id of the Category model to which the Account belongs."""

    # relationships
    currency: Mapped["Currency"] = relationship(foreign_keys=[currency_id])
    """(Currency): The Currency associated with the Account."""
    category: Mapped["Category"] = relationship(foreign_keys=[category_id])
    """(`Category`, optional): The Category to which the Account belongs."""

    def _get_account_code(self, session) -> int:
        # Deleted and destroyed Accounts count too: their codes were
        # used, and reissuing one would make two Accounts share a
        # code in the Entity's history.
        current_count = (
            session.query(Account)
            .filter(Account.entity_id == self.entity_id)
            .filter(Account.account_type == self.account_type)
            .execution_options(include_deleted=True, ignore_isolation=True)
            .count()
        )

        return (
            int(config.accounts["types"][self.account_type.name]["account_code"])
            + current_count
            + getattr(self, "session_index", 1)
        )

    def __repr__(self) -> str:
        return f"{self.account_type} {self.name} <{self.account_code}>"

    def balance_movement(
        self, session, start_date: datetime, end_date: datetime, local: bool = False
    ) -> Decimal:
        """
        Get the change in the account balance between the given dates.

        Args:
            session (Session): The accounting session to which the Account belongs.
            start_date (datetime): The earliest transaction date for Transaction amounts to be
                included in the balance.
            end_date (datetime): The latest transaction date for Transaction amounts to be included
                in the balance.
            local (bool): Whether to give the change in the Entity's reporting Currency
                instead of the Account's own Currency. Defaults to False.

        Returns:
            Decimal: The difference between the balance of the Account at the start date and
            end date.
        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Ledger,
        )

        # A movement has no opening balance, so its range may span
        # Reporting Periods.
        start_date, end_date, _, _ = get_dates(
            session, start_date, end_date, single_period=False
        )

        return self._ledger_movement(
            session,
            Ledger.transaction_date >= start_date,
            Ledger.transaction_date <= end_date,
            local=local,
        )

    @property
    def is_monetary(self) -> bool:
        """Whether the Account holds monetary items: its own setting, else its type's."""
        if self.monetary is not None:
            return self.monetary
        return self.account_type.name in config.accounts.get("monetary", {}).get(
            "types", []
        )

    def sums_local(self, local: bool = False) -> bool:
        """
        Whether the Account's balances add amounts in the Entity's reporting Currency.

        They do when they are asked for in the reporting Currency, and when the Account is in
        it: every amount posted to such an Account has its value in the reporting Currency,
        whatever the Currency of its Transaction. Balances of an Account in a foreign
        Currency add only the amounts posted in that Currency. An Entity with no reporting
        Currency converts nothing, so its Accounts add the amounts posted in their own
        Currency, as before.

        Args:
            local (bool): Whether the balance is asked for in the reporting Currency.

        Returns:
            bool: True to add local amounts from every Currency, False to add the amounts
            posted in the Account's Currency.
        """
        reporting = self.entity.currency_id if self.entity is not None else None
        if reporting is None:
            return False
        return local or self.currency_id == reporting

    def balance_currency_code(self, local: bool = False) -> str:
        """
        The code of the Currency the Account's balances are given in.

        Args:
            local (bool): Whether the balances are asked for in the reporting Currency.

        Returns:
            str: The reporting Currency's code when the balances add local amounts (see
            `sums_local`), otherwise the Account's own Currency's code.
        """
        return (self.entity.currency if self.sums_local(local) else self.currency).code

    def _ledger_movement(self, session, *date_criteria, local: bool = False) -> Decimal:
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Balance,
            Ledger,
        )

        local = self.sums_local(local)
        query = (
            session.query(Ledger.amount_sum(local))
            .filter(*date_criteria)
            .filter(Ledger.post_account_id == self.id)
            .filter(Ledger.entity_id == self.entity_id)
        )
        if not local:
            query = query.filter(Ledger.currency_id == self.currency_id)
        return (
            query.filter(Ledger.entry_type == Balance.BalanceType.DEBIT).scalar() or 0
        ) - (
            query.filter(Ledger.entry_type == Balance.BalanceType.CREDIT).scalar() or 0
        )

    def _balance_before(
        self, session, start_date: datetime, period_start: datetime, local: bool = False
    ) -> Decimal:
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Ledger,
        )

        opening = self.opening_balance(session, period_start.year, local=local)
        if start_date <= period_start:
            return opening

        return opening + self._ledger_movement(
            session,
            Ledger.transaction_date >= period_start,
            Ledger.transaction_date < start_date,
            local=local,
        )

    @staticmethod
    def _bulk_balances(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
        session, account_types, start_date, end_date, period_start, period_id
    ) -> dict:
        """
        The opening balance and movement of every Account of the types, by Account id, as
        `_balance_before` and `balance_movement` give them for one, in two queries whatever
        the number of Accounts.
        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Balance,
            Ledger,
        )

        # The table rather than the model, whose recyclable row is not needed here.
        accounts = Account.__table__
        local = session.entity.currency_id is not None
        debit = Balance.BalanceType.DEBIT

        def scoped(query, model, account_id):
            query = (
                query.join(accounts, accounts.c.id == account_id)
                .where(accounts.c.account_type.in_(account_types))
                .where(accounts.c.entity_id == session.entity.id)
                .where(model.entity_id == session.entity.id)
            )
            # Without a reporting Currency, only amounts in the Account's own count.
            return (
                query
                if local
                else query.where(model.currency_id == accounts.c.currency_id)
            )

        def signed(value, entry_type):
            return (value or 0) if entry_type == debit else -(value or 0)

        opening, movement = defaultdict(int), defaultdict(int)
        amount = Balance.local_amount if local else Balance.amount
        for account_id, entry_type, total in session.execute(
            scoped(
                select(Balance.account_id, Balance.balance_type, func.sum(amount)),
                Balance,
                Balance.account_id,
            )
            .where(Balance.reporting_period_id == period_id)
            .group_by(Balance.account_id, Balance.balance_type)
        ):
            opening[account_id] += signed(total, entry_type)

        amount = Ledger.local_amount if local else Ledger.amount
        date = Ledger.transaction_date
        for account_id, entry_type, before, during in session.execute(
            scoped(
                select(
                    Ledger.post_account_id,
                    Ledger.entry_type,
                    func.sum(case((date < start_date, amount))),
                    func.sum(case((date >= start_date, amount))),
                ),
                Ledger,
                Ledger.post_account_id,
            )
            .where(date >= min(start_date, period_start))
            .where(date <= end_date)
            .group_by(Ledger.post_account_id, Ledger.entry_type)
        ):
            opening[account_id] += signed(before, entry_type)
            movement[account_id] += signed(during, entry_type)
        return {
            id_: (opening[id_], movement[id_]) for id_ in opening.keys() | movement.keys()
        }

    @staticmethod
    def section_balances(
        session,
        account_types: list,
        start_date: datetime = None,
        end_date: datetime = None,
        full_balance: bool = True,
    ) -> dict:
        """
        Gets the opening, movement and closing balances of the accounts of the given section
        (account types), organized by category.

        Args:
            session (Session): The accounting session to which the Account belongs.
            account_types (`list` of `Account.AccountType`): The Account types
                belonging to the section.
            start_date (datetime): The earliest transaction date for Transaction amounts to be
                included in the balance.
            end_date (datetime): The latest transaction date for Transaction amounts to be included
                in the balance.
            full_balance (bool): Whether to include opening balance amounts in the balance.

        Returns:
            dict: A summary of the total opening, balance movement and closing balance, which
            details of totals by Category and the Accounts contained in each Category.
                - opening (Decimal): The sum of opening balances of Accounts in the section.
                - movement (Decimal): The movememt of the balances of Accounts in the section.
                - closing (Decimal): The sum of closing balances of Accounts in the section.
                - categories (dict): The Accounts belonging to the section separated by Category.
                - currencies (set): The codes of the currencies of the Accounts summed.
        """
        balances = {"opening": 0, "movement": 0, "closing": 0, "categories": {}}
        # Without opening balances the section is a movement, whose
        # range may span Reporting Periods.
        start_date, end_date, period_start, period_id = get_dates(
            session, start_date, end_date, single_period=full_balance
        )
        currencies = balances["currencies"] = set()

        accounts = session.scalars(
            select(Account)
            .filter(Account.account_type.in_(account_types))
            # L5: explicit entity filter, so this query stays scoped to the
            # session entity even when the global loader filter is off
            # (ignore_isolation) or skipped for column/relationship loads.
            .filter(Account.entity_id == session.entity.id)
        ).all()
        amounts = (
            Account._bulk_balances(
                session, account_types, start_date, end_date, period_start, period_id
            )
            if accounts
            else {}
        )
        for account in accounts:
            account.opening, movement = amounts.get(account.id, (0, 0))
            account.closing = account.opening + movement if full_balance else movement
            # L7: the movement is stored with its true accounting sign.
            # The old code negated it here for the cashflow statement's
            # display, baking a display sign into shared account state;
            # the cashflow statement now applies that sign itself.
            account.movement = movement
            if account.closing != 0 or account.movement != 0:
                # M10: only the accounts actually summed can force a
                # refusal; a zero-balance account in another currency does
                # not block the report.
                # #66: converted amounts count in the reporting currency.
                currencies.add(account.balance_currency_code(local=True))
                category_id, category_name = (
                    (0, Account.AccountType[account.account_type.name].value)
                    if account.category is None
                    else (account.category_id, account.category.name)
                )
                # L7: key the grouping by category id, not by name, so two
                # categories with the same name stay separate report lines.
                # The name is kept in the value for display.
                if category_id in balances["categories"]:
                    balances["categories"][category_id]["total"] += account.closing
                    balances["categories"][category_id]["accounts"].append(account)
                    balances["categories"][category_id]["amounts"].append(
                        (account, account.closing)
                    )
                else:
                    balances["categories"].update(
                        {
                            category_id: {
                                "id": category_id,
                                "name": category_name,
                                "total": account.closing,
                                "accounts": [account],
                                # The Account's own attributes change with the next
                                # report in the session.
                                "amounts": [(account, account.closing)],
                            }
                        }
                    )
                balances["opening"] += account.opening
                balances["movement"] += account.movement
                balances["closing"] += account.closing
        # M10: refuse to sum amounts in different currencies. Converted
        # amounts count in the reporting currency (#66).
        if len(currencies) > 1:
            raise MixedCurrencyError(currencies)
        return balances

    def opening_balance(self, session, year: int = None, local: bool = False) -> Decimal:
        """
        Gets the opening balance for the account for the given year.

        Args:
            session (Session): The accounting session to which the Account belongs.
            year (int): The calendar year for which to retrieve the opening balance.
            local (bool): Whether to give the balance in the Entity's reporting Currency
                instead of the Account's own Currency. Defaults to False.

        Returns:
            Decimal: The total opening balance of the Account for the year.

        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Balance,
        )

        period_id = (
            ReportingPeriod.get_period(
                session, datetime(year, session.entity.year_start, 1, 0, 0, 0)
            ).id
            if year
            else session.entity.reporting_period_id
        )
        local = self.sums_local(local)
        query = (
            session.query(
                func.sum(  # pylint: disable=not-callable
                    Balance.local_amount if local else Balance.amount
                ).label("amount")
            )
            .filter(Balance.reporting_period_id == period_id)
            .filter(Balance.account_id == self.id)
            .filter(Balance.entity_id == self.entity_id)
        )
        if not local:
            query = query.filter(Balance.currency_id == self.currency_id)
        return (
            query.filter(Balance.balance_type == Balance.BalanceType.DEBIT).scalar()
            or 0
        ) - (
            query.filter(Balance.balance_type == Balance.BalanceType.CREDIT).scalar()
            or 0
        )

    def closing_balance(
        self, session, end_date: datetime = None, local: bool = False
    ) -> Decimal:
        """
        Gets the closing balance of the Account as at the given date.

        Args:
            session (Session): The accounting session to which the Account belongs.
            end_date (datetime): The latest transaction date for Transaction
                amounts to be included in the balance.
            local (bool): Whether to give the balance in the Entity's reporting Currency
                instead of the Account's own Currency. Defaults to False.

        Returns:
            Decimal: The closing balance of the Account as at the end date.

        """

        start_date, end_date, period_start, _ = get_dates(session, None, end_date)

        return self.opening_balance(
            session, period_start.year, local=local
        ) + self.balance_movement(session, start_date, end_date, local=local)

    def _open_item_periods(self, session, period_id) -> list:
        """
        The Reporting Periods whose Balances can still be outstanding in the given one.

        An open item entered as a Balance stays with the Reporting Period it was entered
        in. Where closing that period carried the Accounts' totals forward, the item itself
        was not entered again, so it is still looked for there.
        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Balance,
        )

        ids = [period_id]
        carried = set(
            session.scalars(
                select(Balance.reporting_period_id)
                .where(Balance.entity_id == self.entity_id)
                .where(Balance.carried_forward.is_(True))
                .distinct()
            )
        )
        if not carried:
            return ids
        periods = {
            period.id: period
            for period in session.scalars(
                select(ReportingPeriod).where(
                    ReportingPeriod.entity_id == self.entity_id
                )
            )
        }
        by_year = {period.calendar_year: id_ for id_, period in periods.items()}
        while ids[-1] in carried:
            previous = by_year.get(periods[ids[-1]].calendar_year - 1)
            if previous is None:
                break
            ids.append(previous)
        return ids

    def statement(  # pylint: disable=too-many-locals
        self,
        session,
        start_date: datetime = None,
        end_date: datetime = None,
        schedule: bool = False,
        local: bool = False,
    ) -> dict:
        # pylint: disable=line-too-long
        """
        Gets a chronological listing of the Transactions posted to the Account between
            the dates given.

        Args:
            session (Session): The accounting session to which the Account belongs.
            start_date (datetime): The earliest transaction date for Transaction amounts
                to be included in the statement.
            end_date (datetime): The latest transaction date for Transaction amounts to
                be included in the statement.
            schedule (bool): Whether to exclude assignable Transactions and only list
                clearable Transactions with outstanding amounts. Assignments are included
                through the end date.
            local (bool): Whether to give a statement's amounts in the Entity's reporting
                Currency instead of the Account's own Currency. A schedule is always in the
                Account's own Currency, and gives each Transaction's outstanding amount in
                the reporting Currency as well, as local_uncleared_amount, at the rate of
                the Transaction. Defaults to False.

        Raises:
            InvalidAccountTypeError: If the Account type is not Receivable or Payable.

        Returns:
            dict: With a A summary of the opening and closing balance in the case of
            a statement, the total, cleared and uncleared amounts if its a schedule
            together with a list of Transactions.

            Statements.
                - opening_balance (Decimal): The balance of the Account at the beginning of the statement period.
                - transactions (list): Transactions posted to the Account during the period.
                - closing_balance (Decimal): The balance of the Account at the end of the statement period.
            Schedule.
                - transactions (list): Outstanding clearable Transactions posted to the Account as at the end date.
                - total_amount (Decimal): The total amount of the Transactions in the Schedule.
                - cleared_amount (Decimal): The amount of the Transactions in the Schedule that has been cleared.
                - uncleared_amount (Decimal): The amount of the Transactions in the Schedule that is still outstanding.
        """
        # pylint: enable=line-too-long
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Transaction,
            Ledger,
            Assignment,
            Balance,
        )

        if schedule and self.account_type not in [
            Account.AccountType.RECEIVABLE,
            Account.AccountType.PAYABLE,
        ]:
            raise InvalidAccountTypeError(
                "Only Receivable and Payable Accounts can have a statement/schedule."
            )
        start_date, end_date, period_start, period_id = get_dates(
            session, start_date, end_date
        )
        local = not schedule and self.sums_local(local)
        reporting = self.entity.currency

        statement = (
            {
                "transactions": [],
                "total_amount": 0,
                "cleared_amount": 0,
                "uncleared_amount": 0,
            }
            if schedule
            else {
                "opening_balance": self._balance_before(
                    session, start_date, period_start, local=local
                ),
                "transactions": [],
                "closing_balance": 0,
            }
        )
        balances = []

        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore", "SELECT statement has a cartesian product.*", exc.SAWarning
            )
            ledger = aliased(Ledger, flat=True)
            transactions = (
                session.query(Transaction)
                .join(ledger, ledger.transaction_id == Transaction.id)
                .filter(Transaction.transaction_date <= end_date)
                .filter(
                    or_(
                        ledger.post_account_id == self.id,
                        ledger.folio_account_id == self.id,
                    )
                )
                .filter(Transaction.entity_id == self.entity_id)
                .filter(Ledger.entity_id == self.entity_id)
            )
            if not local:
                transactions = transactions.filter(
                    Transaction.currency_id == self.currency_id
                )
            if schedule:
                transactions = transactions.filter(
                    Transaction.transaction_type.in_(Assignment.clearables)
                )

                # The Balances of the end date's Reporting Period, up to the
                # end date: a mid-year Balance dated after it is left out,
                # so no negative age can arise.
                balances = (
                    session.query(Balance)
                    .filter(Balance.account_id == self.id)
                    .filter(
                        Balance.reporting_period_id.in_(
                            self._open_item_periods(session, period_id)
                        )
                    )
                    .filter(Balance.carried_forward.is_(False))
                    .filter(Balance.transaction_date <= end_date)
                    .filter(Balance.entity_id == self.entity_id)
                    .order_by(Balance.transaction_date)
                )
            else:
                transactions = transactions.filter(
                    Transaction.transaction_date >= start_date
                )
                balance = statement["closing_balance"] = statement["opening_balance"]

            for transaction in list(balances) + list(
                transactions.order_by(Transaction.transaction_date).distinct()
            ):
                if schedule:
                    cleared = transaction.cleared(session, end_date=end_date)
                    if (
                        transaction.amount  # pylint: disable=too-many-boolean-expressions
                        - cleared
                        == 0
                        or (
                            transaction.transaction_type
                            == Transaction.TransactionType.JOURNAL_ENTRY
                            and (
                                (
                                    self.account_type == Account.AccountType.RECEIVABLE
                                    and transaction.credited
                                )
                                or (
                                    self.account_type == Account.AccountType.PAYABLE
                                    and not transaction.credited
                                )
                            )
                        )
                    ):
                        continue
                    (
                        transaction.cleared_amount,
                        transaction.uncleared_amount,
                        transaction.age,
                    ) = (
                        cleared,
                        transaction.amount - cleared,
                        (end_date - transaction.transaction_date).days,
                    )
                    transaction.local_uncleared_amount = money_quantize(
                        Decimal(transaction.uncleared_amount)
                        * Decimal(
                            1
                            if transaction.exchange_rate is None
                            else transaction.exchange_rate
                        ),
                        reporting.decimal_places if reporting else None,
                    )
                    statement["total_amount"] += transaction.amount
                    statement["cleared_amount"] += transaction.cleared_amount
                    statement["uncleared_amount"] += transaction.uncleared_amount
                else:
                    contribution = transaction.contribution(session, self, local=local)
                    balance += contribution
                    transaction.balance = balance

                    transaction.debit, transaction.credit = (
                        (0, abs(contribution))
                        if contribution < 0
                        else (contribution, 0)
                    )
                    statement["closing_balance"] = balance

                statement["transactions"].append(transaction)

        return statement

    def validate(self, session) -> None:
        """
        Validates the Account properties.

        Args:
            session (Session): The accounting session to which the Account belongs.

        Raises:
            InvalidCategoryAccountTypeError: If the account type of the Account
                does not match that of its assigned Category.
            ForeignCurrencyAccountError: If the Account is being created in
                a currency other than the Entity's reporting currency while
                the Entity is not multi-currency.
            InvalidStatementCategoryError: If the statement category is not one for the
                type of the Account.
            PostedRecordError: If the account type or currency is changed after
                Transactions were posted to the Account or it was given a Balance.

        Returns:
            None
        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Category,
            Currency,
            Entity,
        )

        changed = self.changed_fields(
            session, "account_type", "currency_id", "entity_id"
        )
        if changed and self._is_used(session):
            raise PostedRecordError("Account", changed)

        self._check_statement_category()

        self.name = self.name.title()
        if (
            self.account_code is None
            or len(inspect(self).attrs.account_type.history.deleted) > 0
        ):
            self.account_code = self._get_account_code(session)

        # M10: multi_currency means something. An Entity that is not
        # multi-currency and has a reporting currency set takes no new
        # Account in another currency, so the mixed sums the reports
        # refuse cannot be created in the first place. An Entity with
        # no reporting currency set behaves as before, so existing
        # users are not broken. Only creation is refused; Accounts
        # that already exist are left alone.
        if inspect(self).pending and self.entity_id is not None:
            entity = session.get(Entity, self.entity_id)
            if (
                entity is not None
                and not entity.multi_currency
                and entity.currency_id is not None
                and self.currency_id != entity.currency_id
            ):
                reporting = session.get(Currency, entity.currency_id)
                account_currency = session.get(Currency, self.currency_id)
                raise ForeignCurrencyAccountError(
                    entity.name,
                    reporting.code if reporting is not None else entity.currency_id,
                    account_currency.code
                    if account_currency is not None
                    else self.currency_id,
                )

        if self.category_id:
            # Looked up without isolation so a Category of another
            # Entity, which the filtered lookup hid and then crashed
            # on, is refused with a domain error instead.
            category = session.get(
                Category, self.category_id, ignore_isolation=True
            )
            if category is None or category.entity_id != self.entity_id:
                raise InvalidCategoryError(self.category_id)
            if self.account_type != category.category_account_type:
                raise InvalidCategoryAccountTypeError(
                    self.account_type.value, category.category_account_type.value
                )

    def _check_statement_category(self) -> None:
        if self.statement_category is None:
            return
        income = {
            account_type
            for section in config.reports["income_statement"]["sections"].values()
            for account_type in section["account_types"]
        }
        allowed = [
            category
            for category in self.StatementCategory
            if (
                self.account_type == self.AccountType.EQUITY
                if category.name.startswith("OCI")
                else self.account_type.name in income
            )
        ]
        if self.statement_category not in allowed:
            raise InvalidStatementCategoryError(
                self.statement_category, self.account_type, allowed
            )

    def _is_used(self, session) -> bool:
        """Whether the Account has any Ledgers or opening Balances, in any period."""
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Balance,
            Ledger,
        )

        return any(
            session.scalars(
                # A deleted Balance counts: it can be restored onto the Account.
                query.limit(1).execution_options(
                    ignore_isolation=True, include_deleted=True
                )
            ).first()
            is not None
            for query in (
                select(Ledger.id).where(
                    or_(
                        Ledger.post_account_id == self.id,
                        Ledger.folio_account_id == self.id,
                    )
                ),
                select(Balance.id).where(Balance.account_id == self.id),
            )
        )

    def validate_delete(self, session) -> None:
        """
        Validates if the account can be deleted.

        Args:
            session (Session): The accounting session to which the Account belongs.

        Raises:
            HangingTransactionsError: If the Account has had Transactions during the
                current Reporting period.

        Returns:
            None
        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Ledger,
        )

        if (
            session.query(func.count(Ledger.id))  # pylint: disable=not-callable
            .filter(Ledger.entity_id == self.entity_id)
            .filter(
                or_(
                    Ledger.post_account_id == self.id,
                    Ledger.folio_account_id == self.id,
                )
            )
            .scalar()
            > 0
        ):
            raise HangingTransactionsError("Account")
