# tests/test_loaded_drafts.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""A Transaction loaded from the database follows the same rules as a new one."""

from datetime import datetime
from decimal import Decimal

import pytest

from python_accounting import transactions
from python_accounting.database.session import get_session
from python_accounting.exceptions import (
    InvalidLineItemAccountError,
    InvalidMainAccountError,
    InvalidTaxChargeError,
)
from python_accounting.models import Account, Entity, LineItem, Tax, Transaction

Type = Account.AccountType

# Transaction class: main Account type, Line Item Account type
DOCUMENTS = {
    "CashSale": (Type.BANK, Type.OPERATING_REVENUE),
    "ClientInvoice": (Type.RECEIVABLE, Type.OPERATING_REVENUE),
    "CreditNote": (Type.RECEIVABLE, Type.OPERATING_REVENUE),
    "ClientReceipt": (Type.RECEIVABLE, Type.BANK),
    "CashPurchase": (Type.BANK, Type.OPERATING_EXPENSE),
    "SupplierBill": (Type.PAYABLE, Type.OPERATING_EXPENSE),
    "DebitNote": (Type.PAYABLE, Type.OPERATING_EXPENSE),
    "SupplierPayment": (Type.PAYABLE, Type.BANK),
    "ContraEntry": (Type.BANK, Type.BANK),
    "JournalEntry": (Type.RECEIVABLE, Type.OPERATING_REVENUE),
}
TRADING = [name for name in DOCUMENTS if name != "JournalEntry"]


def _account(session, entity_id, currency_id, account_type) -> Account:
    account = Account(
        name="Test account",
        account_type=account_type,
        currency_id=currency_id,
        entity_id=entity_id,
    )
    session.add(account)
    session.flush()
    return account


def _line(session, entity_id, account, **values) -> LineItem:
    line = LineItem(
        narration="Test line",
        account_id=account.id,
        amount=100,
        entity_id=entity_id,
        **values,
    )
    session.add(line)
    session.flush()
    return line


@pytest.fixture
def load_draft(engine, session, entity, currency):
    """Returns a function that saves a draft and loads it in another session."""
    opened = []

    def load(name):
        main_type, line_type = DOCUMENTS[name]
        main = _account(session, entity.id, currency.id, main_type)
        line_account = _account(session, entity.id, currency.id, line_type)
        draft = getattr(transactions, name)(
            narration="Test draft",
            transaction_date=datetime.now(),
            account_id=main.id,
            entity_id=entity.id,
        )
        session.add(draft)
        session.flush()
        draft.line_items.add(_line(session, entity.id, line_account))
        session.commit()
        draft_id, entity_id = draft.id, entity.id
        session.commit()

        other = get_session(engine)
        opened.append(other)
        other.entity = other.get(Entity, entity_id)
        return other, other.get(Transaction, draft_id)

    yield load
    for other in opened:
        other.close()


@pytest.mark.parametrize("name", DOCUMENTS)
def test_a_loaded_draft_can_be_edited_and_posted(load_draft, name):
    """Every type of Transaction can be finished in a later session."""
    other, draft = load_draft(name)
    assert type(draft).__name__ == name

    draft.narration = "Edited"
    other.commit()
    draft.post(other)
    other.commit()

    assert draft.narration == "Edited"
    assert draft.is_posted
    assert draft.amount == Decimal(100)
    assert abs(draft.account.closing_balance(other)) == Decimal(100)


@pytest.mark.parametrize("name", TRADING)
def test_a_loaded_draft_keeps_its_account_rules(load_draft, name):
    """A loaded draft refuses the wrong Accounts, as a new one does."""
    other, draft = load_draft(name)
    equity = _account(other, draft.entity_id, draft.currency_id, Type.EQUITY)
    line = _line(other, draft.entity_id, equity)

    with pytest.raises(InvalidLineItemAccountError):
        draft.line_items.add(line)

    draft.account_id = equity.id
    with pytest.raises(InvalidMainAccountError):
        other.flush()


def test_a_loaded_contra_entry_refuses_tax(load_draft):
    """A Contra Entry can't be taxed, whether it is new or loaded."""
    other, draft = load_draft("ContraEntry")
    control = _account(other, draft.entity_id, draft.currency_id, Type.CONTROL)
    bank = _account(other, draft.entity_id, draft.currency_id, Type.BANK)
    tax = Tax(
        name="VAT", code="VAT", rate=10, account_id=control.id, entity_id=draft.entity_id
    )
    other.add(tax)
    other.flush()

    with pytest.raises(InvalidTaxChargeError):
        draft.line_items.add(_line(other, draft.entity_id, bank, tax_id=tax.id))
