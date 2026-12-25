# examples/fixed_assets.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
A fixed asset register on top of the library: an example of a module of your own.

It is not installed with the library. Copy it into your application and change it: other
depreciation methods, components or impairment go in here, not in the library.

It shows what a module needs. Its models are those of the library, so they belong to an
Entity, can be deleted and restored, and are validated by the session. Everything it posts is
an ordinary Journal Entry, so the reports and the verification of the Ledger need no change.
And it works out what was posted from the Ledger instead of keeping amounts of its own, so
the two cannot disagree, not even after a Journal Entry is reversed.

Depreciation is straight-line (IAS 16.62), by month. An asset bought during a month is
depreciated for that whole month.

"""
import calendar
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import ForeignKey, String, or_, select
from sqlalchemy.orm import Mapped, mapped_column, relationship

from python_accounting.mixins import IsolatingMixin
from python_accounting.models import (
    Account,
    Base,
    Ledger,
    LineItem,
    Recyclable,
    Transaction,
)
from python_accounting.models.base import amount_type
from python_accounting.transactions import JournalEntry
from python_accounting.utils.rounding import money_quantize


class FixedAsset(IsolatingMixin, Recyclable):
    """An asset that is depreciated over its useful life."""

    __tablename__ = "fixed_asset"
    __mapper_args__ = {"polymorphic_identity": "FixedAsset"}

    id: Mapped[int] = mapped_column(ForeignKey("recyclable.id"), primary_key=True)
    """(int): The primary key of the Fixed Asset database record."""
    name: Mapped[str] = mapped_column(String(255))
    """(str): What the asset is."""
    available_from: Mapped[datetime] = mapped_column()
    """(datetime): When it could first be used, which starts depreciation (IAS 16.55)."""
    cost: Mapped[Decimal] = mapped_column(amount_type())
    """(Decimal): What it cost, as posted to the asset Account."""
    residual_value: Mapped[Decimal] = mapped_column(amount_type(), default=0)
    """(Decimal): What it is expected to be worth at the end of its useful life."""
    useful_life: Mapped[int] = mapped_column()
    """(int): The number of months it is expected to be used."""
    disposed_on: Mapped[datetime] = mapped_column(nullable=True)
    """(`datetime`, optional): When it was sold or scrapped."""
    asset_account_id: Mapped[int] = mapped_column(ForeignKey("account.id"))
    """(int): The id of the Non Current Asset Account that holds its cost."""
    depreciation_account_id: Mapped[int] = mapped_column(ForeignKey("account.id"))
    """(int): The id of the Contra Asset Account that holds its depreciation to date."""
    expense_account_id: Mapped[int] = mapped_column(ForeignKey("account.id"))
    """(int): The id of the expense Account its depreciation is charged to."""

    asset_account: Mapped["Account"] = relationship(foreign_keys=[asset_account_id])
    """(Account): The Non Current Asset Account that holds its cost."""

    def __repr__(self) -> str:
        return f"{self.name}: {self.cost} over {self.useful_life} months"

    def validate(self, session) -> None:
        """
        Validates the Fixed Asset. The session calls this before saving it.

        Raises:
            ValueError: If an amount or the useful life makes no sense, or an Account has
                the wrong type or is not the Entity's.
        """
        self.cost = Decimal(self.cost)
        self.residual_value = Decimal(self.residual_value or 0)
        if self.useful_life <= 0:
            raise ValueError("The useful life must be at least a month.")
        if not 0 <= self.residual_value <= self.cost:
            raise ValueError("The residual value must be between 0 and the cost.")
        kinds = Account.AccountType
        for account_id, allowed in (
            (self.asset_account_id, [kinds.NON_CURRENT_ASSET]),
            (self.depreciation_account_id, [kinds.CONTRA_ASSET]),
            (
                self.expense_account_id,
                [kinds.OPERATING_EXPENSE, kinds.DIRECT_EXPENSE]
                + [kinds.OVERHEAD_EXPENSE, kinds.OTHER_EXPENSE],
            ),
        ):
            # The session only finds Accounts of its own Entity.
            account = session.scalar(select(Account).where(Account.id == account_id))
            if account is None or account.account_type not in allowed:
                raise ValueError(
                    f"{self.name} needs an Account of type {' or '.join(allowed)}, "
                    f"not {account}."
                )

    def depreciation_to(self, date: datetime) -> Decimal:
        """What should have been charged by the end of the month of the given date."""
        start = self.available_from
        months = (date.year - start.year) * 12 + date.month - start.month + 1
        months = min(max(months, 0), self.useful_life)
        # From the total each time, so that rounding does not add up over the months.
        return money_quantize(
            (self.cost - self.residual_value) * months / self.useful_life,
            self.asset_account.currency.decimal_places,
        )

    def accumulated(self, session, date: datetime) -> Decimal:
        """What was charged up to a date, from the Ledger, reversals included."""
        entries = select(FixedAssetEntry.transaction_id).where(
            FixedAssetEntry.asset_id == self.id
        )
        reversals = select(Transaction.id).where(Transaction.reverses_id.in_(entries))
        return -sum(
            (
                ledger.amount if ledger.entry_type.name == "DEBIT" else -ledger.amount
                for ledger in session.scalars(
                    select(Ledger)
                    .where(Ledger.post_account_id == self.depreciation_account_id)
                    .where(Ledger.transaction_date <= date)
                    .where(
                        or_(
                            Ledger.transaction_id.in_(entries),
                            Ledger.transaction_id.in_(reversals),
                        )
                    )
                )
            ),
            Decimal(0),
        )


class FixedAssetEntry(IsolatingMixin, Base):  # pylint: disable=too-few-public-methods
    """Which asset a Journal Entry is for."""

    __tablename__ = "fixed_asset_entry"

    asset_id: Mapped[int] = mapped_column(ForeignKey("fixed_asset.id"))
    """(int): The id of the Fixed Asset."""
    transaction_id: Mapped[int] = mapped_column(ForeignKey("transaction.id"))
    """(int): The id of the Journal Entry."""


@dataclass
class RegisterLine:
    """An asset at a date."""

    asset: FixedAsset
    """(FixedAsset): The asset."""
    accumulated: Decimal
    """(Decimal): Its depreciation posted up to the date."""

    @property
    def carrying_amount(self) -> Decimal:
        """(Decimal): Its cost less the depreciation."""
        return self.asset.cost - self.accumulated


def _end_of_month(date: datetime) -> datetime:
    day = calendar.monthrange(date.year, date.month)[1]
    return datetime(date.year, date.month, day, 23, 59, 59)


def _journal(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    session, asset, date, narration, account_id, lines, credited=True
) -> JournalEntry:
    """Posts a Journal Entry of the main Account against (Account id, amount) lines."""
    journal = JournalEntry(
        narration=narration,
        transaction_date=date,
        account_id=account_id,
        credited=credited,
        entity_id=asset.entity_id,
    )
    items = [
        LineItem(
            narration=narration,
            account_id=line_account_id,
            amount=amount,
            entity_id=asset.entity_id,
        )
        for line_account_id, amount in lines
    ]
    session.add_all([journal, *items])
    session.flush()
    journal.line_items.update(items)
    session.flush()
    journal.post(session)
    session.add(
        FixedAssetEntry(
            asset_id=asset.id, transaction_id=journal.id, entity_id=asset.entity_id
        )
    )
    session.flush()
    return journal


def _assets(session, date) -> list:
    """The Entity's assets in use at a date."""
    return session.scalars(
        select(FixedAsset)
        .where(FixedAsset.available_from <= date)
        .where(or_(FixedAsset.disposed_on.is_(None), FixedAsset.disposed_on > date))
        .order_by(FixedAsset.id)
    ).all()


def depreciate(session, date: datetime, assets: list = None) -> list:
    """
    Posts the depreciation up to the end of the month of a date.

    It posts what is missing, so a month that was skipped is caught up and running it twice
    posts nothing the second time. An asset that has been disposed of is left alone, whatever
    the date: its depreciation went off the books with it, and what was not charged by then
    is part of the gain or loss. It flushes but does not commit.

    Args:
        session (Session): The accounting session.
        date (datetime): Any date in the last month to charge.
        assets (`list`, optional): The assets. Defaults to all in use.

    Returns:
        list: The Journal Entries, one for each asset with something to charge.
    """
    end = _end_of_month(date)
    journals = []
    for asset in _assets(session, end) if assets is None else assets:
        if asset.disposed_on is not None:
            continue
        charge = asset.depreciation_to(end) - asset.accumulated(session, end)
        if charge > 0:
            journals.append(
                _journal(
                    session,
                    asset,
                    end,
                    f"Depreciation of {asset.name} to {end:%Y-%m-%d}",
                    asset.depreciation_account_id,
                    [(asset.expense_account_id, charge)],
                )
            )
    return journals


def dispose(  # pylint: disable=too-many-arguments
    session,
    asset: FixedAsset,
    date: datetime,
    *,
    gain_account_id: int,
    loss_account_id: int,
    proceeds: Decimal = Decimal(0),
    proceeds_account_id: int = None,
) -> list:
    """
    Sells or scraps an asset: takes its cost and depreciation off the books and posts the
    gain or loss (IAS 16.67 to 16.71).

    Depreciate it up to the month before first. The month of disposal is not charged. It
    flushes but does not commit.

    To undo a disposal, reverse its Journal Entries and set `disposed_on` back to None: the
    asset is then in the register and depreciated again.

    Args:
        session (Session): The accounting session.
        asset (FixedAsset): The asset.
        date (datetime): The date of the disposal.
        gain_account_id (int): The id of the Account for a gain, which is not revenue
            (IAS 16.68).
        loss_account_id (int): The id of the Account for a loss.
        proceeds (Decimal): What it was sold for. Defaults to 0.
        proceeds_account_id (`int`, optional): The id of the Account that receives them.

    Raises:
        ValueError: If the asset is already disposed of, depreciation was posted for it
            after the date, or there are proceeds without an Account to receive them.

    Returns:
        list: The Journal Entries.
    """
    if asset.disposed_on is not None:
        raise ValueError(f"{asset.name} was disposed of on {asset.disposed_on:%Y-%m-%d}.")
    accumulated = asset.accumulated(session, date)
    # Depreciation dated later would stay on the books without its asset.
    if asset.accumulated(session, datetime.max) != accumulated:
        raise ValueError(
            f"Depreciation of {asset.name} was posted after {date:%Y-%m-%d}. Reverse it "
            "first, or dispose of the asset at a later date."
        )
    proceeds = Decimal(proceeds)
    if proceeds > 0 and proceeds_account_id is None:
        raise ValueError("The proceeds need an Account to receive them.")
    result = proceeds - (asset.cost - accumulated)

    # Everything goes against the asset Account. The cashflow statement then sees the
    # proceeds as investing, and the gain or loss as not being cash.
    lines = [
        (asset.depreciation_account_id, accumulated),
        (proceeds_account_id, proceeds),
        (loss_account_id, -result),
    ]
    journals = [
        _journal(
            session,
            asset,
            date,
            f"Disposal of {asset.name}",
            asset.asset_account_id,
            [(account_id, amount) for account_id, amount in lines if amount > 0],
        )
    ]
    if result > 0:
        journals.append(
            _journal(
                session,
                asset,
                date,
                f"Gain on disposal of {asset.name}",
                asset.asset_account_id,
                [(gain_account_id, result)],
                credited=False,
            )
        )
    asset.disposed_on = date
    session.flush()
    return journals


def register(session, date: datetime) -> list:
    """
    The assets in use at a date, with their depreciation and carrying amount. Their totals
    agree with the balances of the asset and depreciation Accounts, if nothing else is
    posted to those.

    Args:
        session (Session): The accounting session.
        date (datetime): The date.

    Returns:
        list: A RegisterLine for each asset.
    """
    return [
        RegisterLine(asset, asset.accumulated(session, date))
        for asset in _assets(session, date)
    ]
