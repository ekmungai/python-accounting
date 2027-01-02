# transactions/journal_entry.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
This is the most powerful Transaction in the entire system, capable of 
    directly accessing the ledger.

"""
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from python_accounting.models import Account, Ledger, Transaction
from python_accounting.models.base import check_amount
from python_accounting.mixins import AssigningMixin, ClearingMixin
from python_accounting.utils.rounding import money_quantize
from python_accounting.exceptions import (
    MissingMainAccountAmountError,
    UnbalancedTransactionError,
    InvalidTaxChargeError,
    NegativeValueError,
)


class JournalEntry(  # pylint: disable=too-many-ancestors
    Transaction, AssigningMixin, ClearingMixin
):
    """Class for the Journal Entry Transaction."""

    __tablename__ = None
    __mapper_args__ = {
        "polymorphic_identity": Transaction.TransactionType.JOURNAL_ENTRY,
    }

    def __init__(self, **kw: Any) -> None:
        self.transaction_type = Transaction.TransactionType.JOURNAL_ENTRY
        self.credited = True
        super().__init__(**kw)

    def _validate_subclass_line_items(self, line_item):
        if self.compound and line_item.tax_id:
            raise InvalidTaxChargeError(f"Compound {self.__class__.__name__}")

    def get_compound_entries(self) -> tuple:
        """
        Prepare the compound entries for the Transaction

        Returns:
            tuple: A tuple of debited, credited Line Items
        """

        if not self.compound:
            return (0, 0)

        compound_entries = {"Debit": [], "Credit": []}
        compound_entries["Credit" if self.credited else "Debit"].append(
            [self.account_id, self._round(self.main_account_amount)]
        )

        for line_item in self.current_line_items():
            compound_entries["Credit" if line_item.credited else "Debit"].append(
                [line_item.account_id, self.line_amount(line_item)]
            )
        return compound_entries["Debit"], compound_entries["Credit"]

    def _cancelled(self, session, end_date: datetime = None) -> bool:
        """
        Whether a reversal leaves nothing of the Journal Entry outstanding.

        A reversal is cleared against what it reverses only on the main Account of a simple
        entry. Elsewhere the two cancel without an Assignment. Where a reversal is itself
        reversed, the last entry of an odd number stands in for the first.
        """
        query = select(Transaction.id).where(Transaction.reverses_id == self.id)
        if end_date is not None:
            query = query.where(Transaction.transaction_date <= end_date)
        if session.scalar(query) is not None:
            return True
        earlier, reverses_id = 0, self.reverses_id
        while reverses_id is not None:
            earlier += 1
            reverses_id = session.scalar(
                select(Transaction.reverses_id).where(Transaction.id == reverses_id)
            )
        return earlier % 2 == 1

    def _clears_by_assignment(self, session, account: Account) -> bool:
        """Whether a reversal of the entry, or the entry it reverses, clears by Assignment."""
        if self.compound or account.id != self.account_id:
            return False
        return self.reverses_id is None or not session.scalar(
            select(Transaction.compound).where(Transaction.id == self.reverses_id)
        )

    def posted_to(
        self, session, account: Account, end_date: datetime = None
    ) -> Decimal:
        """
        Gets what the Journal Entry posted to an Account as an open item, before anything
        cleared it, whether the Account is its main Account or that of a Line Item.

        Args:
            session (Session): The accounting session to which the Journal Entry belongs.
            account (Account): The Account.
            end_date (datetime, optional): Count reversals at or before this timestamp.
                Defaults to all reversals.

        Returns:
            Decimal: The net amount in the Account's Currency, debit positive, 0 if it was
            reversed, or None if the Journal Entry is not posted to the Account.
        """
        if self._clears_by_assignment(session, account):
            return super().posted_to(session, account, end_date)
        local = account.sums_local()
        if not local and self.currency_id != account.currency_id:
            return None
        if (
            session.scalars(
                select(Ledger.id)
                .where(Ledger.transaction_id == self.id)
                .where(Ledger.post_account_id == account.id)
                .limit(1)
            ).first()
            is None
        ):
            return None
        if self._cancelled(session, end_date):
            return Decimal(0)
        return money_quantize(self.contribution(session, account, local=local))

    def validate(self, session) -> None:
        """
        Validates the Journal Entry properties

        Args:
            session (Session): The accounting session to which the Journal Entry belongs.

        Raises:
            UnbalancedTransactionError: If the debit amounts do not equal the credit amounts.
            FloatAmountError: If the main account amount is a float.

        Returns:
            None

        """

        # L2: a float main account amount is rejected, as a float Line
        # Item amount is, before the balance check compares it.
        check_amount(
            self.main_account_amount, self.__class__.__name__, "main_account_amount"
        )

        if self.main_account_amount is not None and self.main_account_amount < 0:
            raise NegativeValueError(
                self.__class__.__name__, "main_account_amount"
            )

        if self.compound:
            if not self.main_account_amount:
                raise MissingMainAccountAmountError

            debit_amounts, credit_amounts = self.get_compound_entries()

            if (
                sum(d[1] for d in debit_amounts) != sum(c[1] for c in credit_amounts)
                and self.current_line_items()
            ):
                raise UnbalancedTransactionError

        super().validate(session)
