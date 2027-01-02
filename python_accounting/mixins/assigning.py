# mixins/assigning.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Provides functionality to assignable Transactions for clearing clearable Transactions.

"""

from decimal import Decimal
from sqlalchemy import func, select


class AssigningMixin:
    """
    This class provides assignable Transactions functionality for
    clearing clearable Transactions.

    """

    def balance(self, session) -> Decimal:
        """
        Gets how much of the Transaction amount is remaining available for assigning
            to clearable Transactions.

        Args:
            session (Session): The accounting session to which the Transaction belongs.

        Returns:
            Decimal: The difference between the Transaction
            amount and the total amount of assignments made to it.
        """

        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Assignment,
        )

        return self.amount - (
            (
                session.query(
                    func.sum(Assignment.amount).label(  # pylint: disable=not-callable
                        "amount"
                    )
                )
                .filter(Assignment.transaction_id == self.id)
                .filter(Assignment.entity_id == self.entity_id)
            ).scalar()
            or 0
        )

    def assignments(self, session) -> list:
        """
        Gets the assignments made on the Transaction.

        Args:
            session (Session): The accounting session to which the Transaction belongs.

        Returns:
            A List of assignments made for the Transaction.
        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Assignment,
        )

        return session.scalars(
            select(Assignment)
            .filter(Assignment.transaction_id == self.id)
            # L5: explicit entity filter; see Account.section_balances.
            .filter(Assignment.entity_id == self.entity_id)
        ).all()

    def unassign(self, session) -> None:
        """
        Removes all assignments made to this Transaction.

        Args:
            session (Session): The accounting session to which the Transaction belongs.

        Returns:
            None
        """
        _ = [session.delete(a) for a in self.assignments(session)]

    def bulk_assign(self, session) -> None:
        """
        Assigns the Transaction's amount to all outstanding clearable Transactions for the
        main account on a FIFO basis.
        Remaining allocation capacity includes all assignments, including future dates.

        Args:
            session (Session): The accounting session to which the Transaction belongs.

        Returns:
            None
        """

        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Assignment,
        )

        balance = self.balance(session)

        # M9: the receipt date is the as-at date for the whole assignment:
        # targets are chosen as at the receipt date, uncleared amounts are
        # measured as at the receipt date, and the assignment is stamped
        # with the receipt date, so the assignment, the target choice, and
        # the reports all agree. A receipt therefore cannot clear an
        # invoice dated after itself.
        receipt_date = self.transaction_date
        for clearable in self.account.statement(session, None, receipt_date, True)[
            "transactions"
        ]:
            if balance == 0:
                break

            # M9: the uncleared amount is measured as at the receipt date,
            # capped by the lifetime uncleared amount. The as-at measure is
            # what the reports see; the lifetime cap is what
            # Assignment.validate enforces (a future-dated reservation
            # still consumes lifetime capacity, so assigning the as-at
            # amount on top of it would overclear). The lifetime amount
            # never exceeds the as-at amount, so the cap is the binding
            # term wherever a future reservation exists.
            uncleared_amount = min(
                clearable.uncleared_amount,
                abs(clearable.posted_to(session, self.account))
                - clearable.cleared(session, account=self.account),
            )
            if uncleared_amount <= 0:
                continue

            assignment = Assignment(
                assignment_date=receipt_date,
                transaction_id=self.id,
                assigned_id=clearable.id,
                assigned_type=clearable.__class__.__name__,
                entity_id=self.entity_id,
            )

            assignment.amount = (
                balance
                if uncleared_amount > balance
                else uncleared_amount
            )
            balance -= assignment.amount
            session.add(assignment)
            session.flush()
