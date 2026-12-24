# tests/test_deleted_line_items.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""A Line Item deleted from a draft is neither counted nor posted (#120)."""
from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import update

from python_accounting.exceptions import (
    MissingLineItemError,
    PostedTransactionError,
    UnbalancedTransactionError,
)
from python_accounting.models import Account, LineItem, Recyclable, Recycled, Tax
from python_accounting.transactions import CashSale, JournalEntry


@pytest.fixture
def accounts(session, entity, currency):
    """A bank, a revenue and a tax Account."""
    types = Account.AccountType
    records = [
        Account(
            name=name, account_type=type_, currency_id=currency.id, entity_id=entity.id
        )
        for name, type_ in (
            ("Bank", types.BANK),
            ("Sales", types.OPERATING_REVENUE),
            ("VAT", types.CONTROL),
        )
    ]
    session.add_all(records)
    session.flush()
    return records


def _lines(session, transaction, account, amounts, **fields):
    session.add(transaction)
    session.flush()
    lines = [
        LineItem(
            narration="Line",
            account_id=account.id,
            amount=amount,
            entity_id=transaction.entity_id,
            **fields,
        )
        for amount in amounts
    ]
    session.add_all(lines)
    session.flush()
    transaction.line_items.update(lines)
    session.commit()
    return lines


@pytest.fixture
def sale(session, entity, accounts):
    """A draft Cash Sale of 100 and 50, each with 10% tax, and its Line Items."""
    bank, sales, vat = accounts
    tax = Tax(name="VAT", code="VAT", rate=10, account_id=vat.id, entity_id=entity.id)
    session.add(tax)
    session.flush()
    transaction = CashSale(
        narration="Sale",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=entity.id,
    )
    lines = _lines(session, transaction, sales, (100, 50), tax_id=tax.id)
    return transaction, lines


@pytest.mark.parametrize("reload", [True, False])
def test_a_deleted_line_item_is_not_counted_or_posted(session, sale, accounts, reload):
    """The amount, the tax and the Ledgers leave it out, reloaded or not."""
    transaction, lines = sale
    session.delete(lines[1])
    if reload:
        session.commit()
        session.expire_all()

    assert transaction.amount == Decimal("110")
    assert transaction.tax["total"] == Decimal("10")

    transaction.post(session)
    session.commit()

    bank, sales, vat = accounts
    assert bank.closing_balance(session) == Decimal("110")
    assert sales.closing_balance(session) == Decimal("-100")
    assert vat.closing_balance(session) == Decimal("-10")
    assert transaction.amount == Decimal("110")
    assert transaction.is_secure(session)


def test_a_draft_with_only_deleted_line_items_is_not_posted(session, sale):
    """It has nothing to post."""
    transaction, lines = sale
    for line_item in lines:
        session.delete(line_item)
    assert transaction.amount == 0
    with pytest.raises(MissingLineItemError):
        transaction.post(session)


def test_a_restored_line_item_counts_again_until_posting(session, sale):
    """Restoring is allowed in a draft, and refused once it was posted without it."""
    transaction, lines = sale
    session.delete(lines[1])
    session.restore(lines[1])
    assert transaction.amount == Decimal("165")

    session.delete(lines[1])
    transaction.post(session)
    session.commit()
    with pytest.raises(PostedTransactionError):
        session.restore(lines[1])
    assert transaction.amount == Decimal("110")


def test_a_compound_entry_must_balance_without_the_deleted_line_item(
    session, entity, accounts
):
    """The deleted Line Item no longer balances the main Account's amount."""
    bank, sales, _ = accounts
    journal = JournalEntry(
        narration="Journal",
        transaction_date=datetime.now(),
        account_id=bank.id,
        compound=True,
        main_account_amount=150,
        entity_id=entity.id,
    )
    lines = _lines(session, journal, sales, (100, 50), credited=False)
    session.delete(lines[1])
    session.commit()
    with pytest.raises(UnbalancedTransactionError):
        journal.post(session)


def test_a_transaction_posted_with_a_deleted_line_item_keeps_its_amount(session, sale):
    """Earlier versions posted it, so the amount stays what the Ledgers say."""
    transaction, lines = sale
    transaction.post(session)
    session.commit()
    session.execute(
        update(Recyclable.__table__)
        .where(Recyclable.__table__.c.id == lines[1].id)
        .values(deleted_at=datetime.now())
    )
    session.add(Recycled(recycled_id=lines[1].id, entity_id=transaction.entity_id))
    session.commit()
    session.expire_all()
    assert lines[1].deleted_at is not None
    assert transaction.amount == Decimal("165")
    session.restore(lines[1])
    assert transaction.amount == Decimal("165")
