# models/line_item.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents the individual entries in a Transaction that will eventually be posted to the Ledger.

"""

from decimal import Decimal
from typing import List, Any
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from sqlalchemy import ForeignKey, Boolean, func, select, String
from python_accounting.mixins import IsolatingMixin
from python_accounting.models.base import amount_type
from python_accounting.models import Recyclable
from python_accounting.exceptions import (
    NegativeValueError,
    HangingTransactionsError,
    PostedTransactionError,
    FloatAmountError,
)


class LineItem(IsolatingMixin, Recyclable):
    """Represents the other side of the double entry from the main account of a Transaction."""

    __tablename__ = "line_item"

    __mapper_args__ = {"polymorphic_identity": "LineItem"}

    id: Mapped[int] = mapped_column(ForeignKey("recyclable.id"), primary_key=True)
    """(int): The primary key of the Line Item database record."""
    narration: Mapped[str] = mapped_column(String(1000))
    """(str): A short description of the Line Item's contribution to the Transaction."""
    quantity: Mapped[Decimal] = mapped_column(amount_type(), default=1)
    """(Decimal): The multiple of the Line Item amount to be posted to the Ledger."""
    amount: Mapped[Decimal] = mapped_column(amount_type())
    """(Decimal): The amount to be posted to the Line Item Account."""
    credited: Mapped[bool] = mapped_column(Boolean, default=False)
    """
    (`bool`, optional): Determines whether the Line Item amount will
    be posted to the credit side of the Line Item Account. Defaults to False.
    """
    tax_inclusive: Mapped[bool] = mapped_column(Boolean, default=False)
    """
    (`bool`, optional): Determines whether the Tax amount of the
    Line Item is included in the Line Item amount. Defaults to False.
    """
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"))
    """(int): The id of the Account model associated with the Line Item."""
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("transaction.id"), nullable=True
    )
    """(`int`, optional): The id of the Transaction model associated with the Line Item."""
    tax_id: Mapped[int] = mapped_column(ForeignKey("tax.id"), nullable=True)
    """(`int`, optional): The id of the Tax model associated with the Line Item."""

    # relationships
    account: Mapped["Account"] = relationship(foreign_keys=[account_id])
    """(Account): The the Account model associated with the Line Item."""
    tax: Mapped["Tax"] = relationship(foreign_keys=[tax_id])
    """(`Tax`, optional): The Tax model associated with the Line Item."""
    transaction: Mapped["Transaction"] = relationship(foreign_keys=[transaction_id])
    """(`Transaction`, optional): The Transaction model associated with the Line Item."""
    ledgers: Mapped[List["Ledger"]] = relationship(
        back_populates="line_item",
        primaryjoin="LineItem.id==Ledger.line_item_id",
    )
    """(list): The Ledger models associated with the Line Item."""

    @validates("ledgers", include_removes=True)
    def validate_ledgers(self, key, ledger, is_remove):
        """
        Validates adding or removing of Line Item Ledgers.

        Raises:
            ValueError: If the Line Item Ledgers are manually added or removed.
        """
        raise ValueError(
            f"Line Item ledgers cannot be {'Removed' if is_remove else 'Added'} manually."
        )

    def __init__(self, **kw: Any) -> None:
        self.quantity = 1
        super().__init__(**kw)

    def __repr__(self) -> str:
        return f"""{self.account.name if self.account else ''}
         <{'Credit' if self.credited else 'Debit'}>: {self.amount * self.quantity}"""

    def _posted_transaction(self, session, *transaction_ids) -> bool:
        """
        Whether any of the Transactions is posted. The Ledgers of a compound Journal Entry
        carry no Line Item, so they are found by Transaction. During a flush the answers
        are kept, so each Transaction is asked about once.
        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Ledger,
        )

        ids = {id_ for id_ in transaction_ids if id_ is not None}
        known = session.info.get("posted_transactions", {})
        if unknown := ids.difference(known):
            posted = set(
                session.scalars(
                    select(Ledger.transaction_id)
                    .where(Ledger.transaction_id.in_(unknown))
                    .distinct()
                    .execution_options(ignore_isolation=True)
                )
            )
            if "posted_transactions" in session.info:
                known.update({id_: id_ in posted for id_ in unknown})
            else:
                return bool(posted)
        return any(known[id_] for id_ in ids)

    def _check_not_posted(self, session) -> None:
        if self.id is None:
            # A new Line Item can name its Transaction by id, without being added to it.
            if self._posted_transaction(session, self.transaction_id):
                raise PostedTransactionError(
                    "Cannot Add Line Items to a Posted Transaction."
                )
            return
        changed = self.changed_fields(
            session,
            "amount",
            "quantity",
            "credited",
            "tax_inclusive",
            "account_id",
            "tax_id",
            "transaction_id",
            "entity_id",
        )
        if changed and self._posted_transaction(
            session, self.stored_value(session, "transaction_id"), self.transaction_id
        ):
            raise PostedTransactionError(
                f"The {', '.join(changed)} of a Posted Transaction's Line Item "
                "cannot be changed."
            )

    def validate(self, session) -> None:
        """
        Validates the Line Item properties.

        Args:
            session (Session): The accounting session to which the Line Item belongs.

        Raises:
            NegativeValueError: If the Line Item amount or quantity is less than 0.
            FloatAmountError: If the Line Item amount or quantity is a float.
            PostedTransactionError: If the Line Item is added to a posted Transaction, or
                anything but its narration is changed after its Transaction was posted.

        Returns:
            None
        """

        # L2: floats are rejected at the validation boundary, naming the
        # field, rather than being coerced silently. Decimal(float)
        # would carry the exact binary expansion into the money value.
        if isinstance(self.amount, float):
            raise FloatAmountError(self.__class__.__name__, "amount")

        if isinstance(self.quantity, float):
            raise FloatAmountError(self.__class__.__name__, "quantity")

        if self.amount < 0:
            raise NegativeValueError(self.__class__.__name__)

        if self.quantity and self.quantity < 0:
            raise NegativeValueError(self.__class__.__name__, "quantity")

        self._check_not_posted(session)

    def validate_delete(self, session) -> None:
        """
        Validates if the line item can be deleted.

        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Ledger,
        )

        if (
            session.query(func.count(Ledger.id))  # pylint: disable=not-callable
            .filter(Ledger.entity_id == self.entity_id)
            .filter(Ledger.line_item_id == self.id)
            .scalar()
            > 0
        ):
            raise HangingTransactionsError("LineItem")
        if self._posted_transaction(session, self.transaction_id):
            raise HangingTransactionsError("LineItem")

    def validate_restore(self, session) -> None:
        """
        Validates if the Line Item can be restored.

        Args:
            session (Session): The accounting session to which the Line Item belongs.

        Raises:
            PostedTransactionError: If its Transaction was posted without it.

        Returns:
            None
        """
        if not self.ledgers and self._posted_transaction(session, self.transaction_id):
            raise PostedTransactionError(
                "Cannot restore a Line Item its Transaction was posted without."
            )
