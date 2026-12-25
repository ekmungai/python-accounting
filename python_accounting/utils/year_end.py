# utils/year_end.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Closes a Reporting Period and carries its balances forward into the next.

The closing balance of every balance sheet Account becomes its opening Balance in the next
Reporting Period, and the net profit of the period is added to retained earnings. Income
statement Accounts start the next period at zero. No closing entry is posted, so the closed
period's own reports, its income statement included, stay as they were.

An Account is carried forward as one total, in its own Currency and in the reporting
Currency. Outstanding invoices, bills, receipts and payments need no entry in the new
period: the originals stay open and can be cleared there.
"""
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import case, func, inspect, select, update

from python_accounting.exceptions import YearEndError
from python_accounting.models import (
    Account,
    Balance,
    Entity,
    Ledger,
    ReportingPeriod,
    Transaction,
)
from python_accounting.models.balance import CARRYING_FORWARD
from python_accounting.reports import BalanceSheet, IncomeStatement
from python_accounting.utils.dates import get_dates

ZERO = Decimal(0)


@dataclass(frozen=True)
class CarriedBalance:
    """The amount one Account takes into the next Reporting Period, debits positive."""

    account: Account
    """(Account): The Account."""
    amount: Decimal
    """(Decimal): Its closing balance in its own Currency."""
    local_amount: Decimal
    """(Decimal): Its closing balance in the Entity's reporting Currency, or the same amount
    if the Entity has none."""


class YearEnd:
    """
    The closing of a Reporting Period.

    Building it reads the balances and writes nothing, so they can be reviewed; ``close``
    saves them and closes the period.

    Args:
        session (Session): The accounting session of the Entity.
        year (int): The calendar year of the Reporting Period to close. The next one must
            exist: it is opened by the first record added to a session once it has begun.
        retained_earnings_id (int): The id of the Equity Account that takes the profit.

    Raises:
        YearEndError: If the period or the next one does not exist, the Account given is not
            an Equity Account in the reporting Currency, or the period's balances do not
            add up to zero, which opening Balances entered by hand can cause.
        MixedCurrencyError: If the Entity has no reporting Currency and balances in more
            than one Currency.
    """

    period: ReportingPeriod
    """(ReportingPeriod): The Reporting Period to close."""
    next_period: ReportingPeriod
    """(ReportingPeriod): The Reporting Period the balances are carried into."""
    net_profit: Decimal
    """(Decimal): The profit of the period, a loss if negative."""
    balances: list
    """(`list` of CarriedBalance): What is carried forward, in Account code order, the
    profit included."""

    def __init__(self, session, year: int, retained_earnings_id: int) -> None:
        self.entity = session.get(Entity, session.entity.id)
        self.period = self._period(session, year)
        self.next_period = self._period(session, year + 1)
        self.retained_earnings = self._retained_earnings(session, retained_earnings_id)
        self.end_date = self.period.interval()["end"]
        self._work_out(session)

    def __repr__(self) -> str:
        return f"Closing of {self.period}: {len(self.balances)} Accounts"

    def _period(self, session, year) -> ReportingPeriod:
        period = session.scalar(
            select(ReportingPeriod)
            .where(ReportingPeriod.entity_id == self.entity.id)
            .where(ReportingPeriod.calendar_year == year)
        )
        if period is None:
            raise YearEndError(f"there is no Reporting Period for {year}.")
        return period

    def _retained_earnings(self, session, account_id) -> Account:
        account = session.get(Account, account_id)
        if account is None or account.account_type != Account.AccountType.EQUITY:
            raise YearEndError("retained earnings must be an Equity Account.")
        if self.entity.currency_id not in (None, account.currency_id):
            raise YearEndError("retained earnings must be in the reporting currency.")
        return account

    def _work_out(self, session) -> None:
        # The reports refuse amounts in different currencies that cannot be added up.
        BalanceSheet(session, self.end_date)
        self.net_profit = Decimal(
            IncomeStatement.net_profit(session, None, self.end_date)
        )
        accounts = session.scalars(
            select(Account)
            .where(Account.entity_id == self.entity.id)
            .where(
                Account.account_type.in_(
                    [Account.AccountType[kind.name] for kind in BalanceSheet.Accounts]
                )
            )
            .order_by(Account.account_code, Account.id)
        ).all()
        carried = self._closing_balances(session, accounts)
        earnings = carried[self.retained_earnings.id]
        carried[self.retained_earnings.id] = replace(
            earnings,
            amount=earnings.amount - self.net_profit,
            local_amount=earnings.local_amount - self.net_profit,
        )
        self.balances = [
            line
            for line in carried.values()
            if line.amount != ZERO or line.local_amount != ZERO
        ]
        difference = sum((line.local_amount for line in self.balances), ZERO)
        if difference != ZERO:
            raise YearEndError(
                f"its debits and credits differ by {abs(difference)}. Check its opening "
                "Balances."
            )

    def _closing_balances(self, session, accounts) -> dict:
        if not accounts:
            return {}
        bounds = get_dates(session, None, self.end_date)
        native = defaultdict(lambda: ZERO)
        local = defaultdict(lambda: ZERO)
        for model, criteria in (
            (Balance, (Balance.reporting_period_id == bounds[3],)),
            (
                Ledger,
                (Ledger.transaction_date >= bounds[0], Ledger.transaction_date <= bounds[1]),
            ),
        ):
            self._add_grouped_sums(session, model, criteria, (native, local))
        reporting_id = self.entity.currency_id
        carried = {}
        for account in accounts:
            amount = (
                local[account.id]
                if reporting_id is not None and account.currency_id == reporting_id
                else native[account.id]
            )
            local_amount = amount if reporting_id is None else local[account.id]
            carried[account.id] = CarriedBalance(account, amount, local_amount)
        return carried

    def _add_grouped_sums(self, session, model, criteria, totals) -> None:
        acct_tbl = Account.__table__
        account_col, type_col = (
            (model.account_id, model.balance_type)
            if model is Balance
            else (model.post_account_id, model.entry_type)
        )
        rows = session.execute(
            select(
                account_col,
                type_col,
                func.sum(  # pylint: disable=not-callable
                    case((model.currency_id == acct_tbl.c.currency_id, model.amount))
                ),
                func.sum(model.local_amount),  # pylint: disable=not-callable
            )
            .join(acct_tbl, acct_tbl.c.id == account_col)
            .where(
                acct_tbl.c.account_type.in_(
                    [Account.AccountType[kind.name] for kind in BalanceSheet.Accounts]
                )
            )
            .where(acct_tbl.c.entity_id == self.entity.id)
            .where(model.entity_id == self.entity.id)
            .where(*criteria)
            .group_by(account_col, type_col)
        )
        for row in rows:
            sign = Decimal(1) if row[1] == Balance.BalanceType.DEBIT else Decimal(-1)
            totals[0][row[0]] += Decimal(row[2] or 0) * sign
            totals[1][row[0]] += Decimal(row[3] or 0) * sign

    def drafts(self, session) -> list:
        """
        The Transactions of the period that are not posted. They are not in the balances,
        and cannot be posted once the period is closed.

        Args:
            session (Session): The accounting session of the Entity.

        Returns:
            list: The Transactions, by date.
        """
        interval = self.period.interval()
        return session.scalars(
            select(Transaction)
            .where(Transaction.entity_id == self.entity.id)
            .where(Transaction.transaction_date >= interval["start"])
            .where(Transaction.transaction_date < interval["end"] + timedelta(seconds=1))
            .where(~select(Ledger.id).where(Ledger.transaction_id == Transaction.id).exists())
            .order_by(Transaction.transaction_date, Transaction.id)
        ).all()

    def close(self, session, reason: str = None) -> list:
        """
        Carries the balances forward and closes the period.

        The balances are worked out again first, so anything posted since the YearEnd was
        built is included. To correct a closed period, set its status back to ADJUSTING,
        post the corrections and close it again: the Balances carried forward before are
        replaced. It flushes but does not commit.

        Nothing can be posted to the period by another session from here until the
        caller's transaction ends: a posting under way is waited for and included, a later
        one waits and is then refused. Where the database's isolation level is REPEATABLE
        READ, as is MySQL's default, start a new transaction before closing (commit or
        roll back first), or the balances are read as of the transaction's start.

        Args:
            session (Session): The accounting session of the Entity.
            reason (`str`, optional): The reason to record with the change of status.

        Raises:
            YearEndError: If the period is closed already, an earlier one is not, the next
                one is closed, or its opening Balances were entered by hand.

        Returns:
            list: The Balances carried forward.
        """
        session.flush()
        self._lock(session)
        self._check_closable(session)
        self._work_out(session)
        session.info[CARRYING_FORWARD] = True
        try:
            for balance in self._next_balances(session, carried=True):
                session.delete(balance)
            balances = [self._balance(line) for line in self.balances]
            session.add_all(balances)
            session.flush()
        finally:
            session.info[CARRYING_FORWARD] = False
        self.period.change_status(session, ReportingPeriod.Status.CLOSED, reason)
        return balances

    def _next_balances(self, session, carried: bool) -> list:
        return session.scalars(
            select(Balance)
            .where(Balance.entity_id == self.entity.id)
            .where(Balance.reporting_period_id == self.next_period.id)
            .where(Balance.carried_forward.is_(carried))
        ).all()

    def _check_closable(self, session) -> None:
        closed = ReportingPeriod.Status.CLOSED
        if self.period.status == closed:
            raise YearEndError("it is closed already. Reopen it first to close it again.")
        if self.next_period.status == closed:
            raise YearEndError(f"{self.next_period} is closed already.")
        earlier = session.scalars(
            select(ReportingPeriod)
            .where(ReportingPeriod.entity_id == self.entity.id)
            .where(ReportingPeriod.calendar_year < self.period.calendar_year)
            .where(ReportingPeriod.status != closed)
            .order_by(ReportingPeriod.calendar_year)
        ).first()
        if earlier is not None:
            raise YearEndError(f"{earlier} has to be closed before it.")
        interval = self.next_period.interval()
        if any(
            balance.transaction_date <= interval["start"]
            for balance in self._next_balances(session, carried=False)
        ):
            raise YearEndError(
                f"{self.next_period} has opening Balances that were entered by hand, which "
                "would count twice. Delete them first."
            )

    def _lock(self, session) -> None:
        # Posting reads the status of its Reporting Period with a shared lock on the
        # period's row (see Transaction.post). Locking the row here first, with a no-op
        # UPDATE as for the Entity lock, makes the closing wait for postings under way,
        # which are then in the balances worked out below, and makes later postings wait
        # for the closing and then find the period closed.
        #
        # The id is taken from the identity key: loading an expired attribute would be
        # this transaction's first read, and under REPEATABLE READ everything after the
        # wait would then be read as of before it.
        table = ReportingPeriod.__table__
        session.connection().execute(
            update(table)
            .where(table.c.id == inspect(self.period).identity[0])
            .values(calendar_year=table.c.calendar_year)
        )
        # Another session may have closed either period while this one waited
        session.refresh(self.period)
        session.refresh(self.next_period)

    def _balance(self, line) -> Balance:
        # The side is that of the amount, or of the reporting currency amount when only that
        # is left. The two can be on opposite sides: the reporting currency amount is then
        # negative, so that it still counts on its own side.
        debit = (line.amount or line.local_amount) > 0
        sign = 1 if debit else -1
        rate = Decimal(1)
        if line.amount * line.local_amount > 0:
            rate = round(line.local_amount / line.amount, 10) or rate
        return Balance(
            transaction_date=self.next_period.interval()["start"] - timedelta(seconds=1),
            transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
            reference=f"Carried forward from {self.period.calendar_year}",
            amount=line.amount * sign,
            local_amount=line.local_amount * sign,
            exchange_rate=rate,
            balance_type=Balance.BalanceType.DEBIT if debit else Balance.BalanceType.CREDIT,
            carried_forward=True,
            account_id=line.account.id,
            reporting_period_id=self.next_period.id,
            entity_id=self.entity.id,
        )
