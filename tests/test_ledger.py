# tests/test_ledger.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

from datetime import datetime
from python_accounting.models import (
    Ledger,
    Account,
    Transaction,
    LineItem,
)


def test_ledger_entity(session, entity, currency):
    """Tests the relationship between a ledger and its associated entity"""

    account1 = Account(
        name="test ledger account",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    account2 = Account(
        name="test line item account",
        account_type=Account.AccountType.RECEIVABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )

    session.add_all([account1, account2])

    transaction = Transaction(
        narration="Test transaction one",
        transaction_date=datetime.now(),
        account_id=account1.id,
        transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
        entity_id=entity.id,
    )
    session.add(transaction)
    session.flush()

    line_item1 = LineItem(
        narration="Test line item one",
        account_id=account2.id,
        amount=10,
        entity_id=entity.id,
    )
    session.add(line_item1)
    session.flush()

    transaction.line_items.add(line_item1)
    session.add(transaction)
    session.flush()

    Ledger.post(session, transaction)
    # Explicit commit: posting no longer commits the session.
    session.commit()

    ledger = transaction.ledgers[0]
    assert ledger.entity.name == "Test Entity"
    assert ledger.post_account.name == "Test Ledger Account"
    assert ledger.folio_account.name == "Test Line Item Account"
    assert ledger.line_item.amount == 10


def test_ledger_hash(session, entity, currency):
    """A posted Ledger's stored hash equals a fresh recomputation."""

    account1 = Account(
        name="test ledger account",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    account2 = Account(
        name="test line item account",
        account_type=Account.AccountType.RECEIVABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )

    session.add_all([account1, account2])

    transaction = Transaction(
        narration="Test transaction one",
        transaction_date=datetime.now(),
        account_id=account1.id,
        transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
        entity_id=entity.id,
    )
    session.add(transaction)
    session.flush()

    line_item1 = LineItem(
        narration="Test line item one",
        account_id=account2.id,
        amount=10,
        entity_id=entity.id,
    )
    session.add(line_item1)
    session.flush()

    transaction.line_items.add(line_item1)
    session.add(transaction)
    session.flush()

    Ledger.post(session, transaction)
    # Explicit commit: posting no longer commits the session.
    session.commit()

    ledgers = transaction.ledgers
    assert len(ledgers) == 2
    first, second = ledgers[0], ledgers[1]
    # The hash is set in the same flush that creates the rows, and
    # it recomputes to the same value from the stored fields.
    assert first.hash is not None
    assert first.hash == first.get_hash(session.connection())
    # The first Ledger of the Entity has no predecessor; the second
    # records the first as its predecessor.
    assert first.previous_hash_id is None
    assert second.previous_hash_id == first.id
    assert second.hash is not None
    assert second.hash == second.get_hash(session.connection())
