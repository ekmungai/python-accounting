# utils/reversal.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Reverses a posted Transaction with a Journal Entry (see Transaction.reverse).

"""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal

from sqlalchemy import or_, select

from python_accounting.exceptions import ReversalError
from python_accounting.models import (
    Account,
    Assignment,
    Balance,
    Ledger,
    LineItem,
    Transaction,
)


def _check_reversible(session, transaction, date) -> None:
    session.flush()
    session.expire(transaction, ["ledgers"])
    if not transaction.is_posted:
        raise ReversalError("it is not posted. Change or delete it instead.")
    if date < transaction.transaction_date:
        raise ReversalError("the reversal is dated before it.")
    if session.scalars(
        select(Transaction.id)
        .where(Transaction.reverses_id == transaction.id)
        .execution_options(include_deleted=True)
    ).first():
        raise ReversalError("it is already reversed.")
    if session.scalars(
        select(Assignment.id)
        .where(Assignment.entity_id == transaction.entity_id)
        .where(
            or_(
                Assignment.transaction_id == transaction.id,
                Assignment.assigned_id == transaction.id,
                Assignment.exchange_difference_id == transaction.id,
            )
        )
    ).first():
        raise ReversalError("it is part of an Assignment. Remove the Assignment first.")


def _net_amounts(transaction) -> dict:
    """What the Transaction's Ledgers add up to on each Account, debits positive."""
    amounts = defaultdict(Decimal)
    for ledger in transaction.ledgers:
        debit = ledger.entry_type == Balance.BalanceType.DEBIT
        amounts[ledger.post_account_id] += ledger.amount if debit else -ledger.amount
    return amounts


def _clear(session, transaction, reversal) -> None:
    """Assigns the reversal and the Transaction to each other, where both are open items."""
    if transaction.compound or reversal.compound:
        return
    account = session.get(Account, transaction.account_id)
    if account.account_type not in (
        Account.AccountType.RECEIVABLE,
        Account.AccountType.PAYABLE,
    ):
        return
    if transaction.transaction_type in Assignment.clearables:
        assigning, cleared = reversal, transaction
    elif transaction.transaction_type in Assignment.assignables:
        assigning, cleared = transaction, reversal
    else:
        return
    session.add(
        Assignment(
            assignment_date=reversal.transaction_date,
            transaction_id=assigning.id,
            assigned_id=cleared.id,
            assigned_type=cleared.__class__.__name__,
            amount=reversal.amount,
            entity_id=reversal.entity_id,
        )
    )
    session.flush()


def reverse_transaction(
    session, transaction: Transaction, date: datetime, narration: str = None
) -> Transaction:
    """
    Posts a Journal Entry that undoes a posted Transaction.

    Args:
        session (Session): The accounting session. It is flushed, not committed.
        transaction (Transaction): The posted Transaction to reverse.
        date (datetime): The date of the reversal.
        narration (`str`, optional): The narration of the reversal.

    Raises:
        ReversalError: If the Transaction cannot be reversed.

    Returns:
        JournalEntry: The posted reversal.
    """
    from python_accounting.transactions import (  # pylint: disable=import-outside-toplevel
        JournalEntry,
    )

    _check_reversible(session, transaction, date)
    amounts = _net_amounts(transaction)
    main_amount = amounts.pop(transaction.account_id, Decimal(0))
    if main_amount == 0:
        raise ReversalError("nothing was posted to its main Account.")

    narration = narration or f"Reversal of {transaction.transaction_no}"
    credited = main_amount > 0
    lines = [
        LineItem(
            narration=narration,
            account_id=account_id,
            amount=abs(amount),
            credited=amount > 0,
            entity_id=transaction.entity_id,
        )
        for account_id, amount in amounts.items()
        if amount != 0
    ]
    # A simple entry has all its Line Items on the side opposite the main Account.
    compound = any(line.credited == credited for line in lines)
    reversal = JournalEntry(
        narration=narration,
        transaction_date=date,
        account_id=transaction.account_id,
        currency_id=transaction.currency_id,
        exchange_rate=transaction.exchange_rate,
        credited=credited,
        compound=compound,
        main_account_amount=abs(main_amount) if compound else Decimal(0),
        decimal_places=transaction.decimal_places,
        reverses_id=transaction.id,
        entity_id=transaction.entity_id,
    )
    session.add_all([reversal, *lines])
    session.flush()
    for line in lines:
        reversal.line_items.add(line)
    session.flush()
    reversal.posted_by_id = session.user_id
    session.flush()
    Ledger.post_reversal(session, transaction, reversal)
    session.expire(reversal, ["ledgers"])
    _clear(session, transaction, reversal)
    return reversal
