# utils/exchange_differences.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Posting of exchange differences.

An exchange difference changes only an Account's balance in the Entity's reporting
Currency. It is posted as a Journal Entry in the reporting Currency between the Account
and the Entity's exchange differences Account, so it has a number and a narration, and
appears in the Account's statement in the reporting Currency.
"""
from datetime import datetime
from decimal import Decimal

from python_accounting.models import Assignment, Entity, LineItem


def post_exchange_difference(  # pylint: disable=too-many-arguments
    session,
    *,
    account_id: int,
    adjustment: Decimal,
    date: datetime,
    narration: str,
):
    """
    Posts an exchange difference to an Account, in the Entity's reporting Currency.

    Args:
        session (Session): The accounting session.
        account_id (int): The id of the Account whose reporting Currency balance changes.
        adjustment (Decimal): The change to that balance, debit positive. The opposite
            side goes to the Entity's exchange differences Account: a debit to the Account
            is a gain, a credit a loss.
        date (datetime): The date of the Journal Entry.
        narration (str): The narration of the Journal Entry and its Line Item.

    Raises:
        MissingExchangeDifferencesAccountError: If the Entity has no exchange differences
            Account.
        InvalidExchangeDifferencesAccountError: If it is not a Non Operating Revenue
            Account in the reporting Currency.

    Returns:
        JournalEntry: The posted Journal Entry. It flushes but does not commit.
    """
    from python_accounting.transactions import (  # pylint: disable=import-outside-toplevel
        JournalEntry,
    )

    entity = session.get(Entity, session.entity.id)
    exchange_account = Assignment.exchange_differences_account(session, entity)
    journal = JournalEntry(
        narration=narration,
        transaction_date=date,
        account_id=account_id,
        currency_id=entity.currency_id,
        credited=adjustment < 0,
        entity_id=entity.id,
    )
    session.add(journal)
    session.flush()
    line_item = LineItem(
        narration=narration,
        account_id=exchange_account.id,
        amount=abs(adjustment),
        entity_id=entity.id,
    )
    session.add(line_item)
    session.flush()
    journal.line_items.add(line_item)
    session.flush()
    journal.post(session)
    return journal
