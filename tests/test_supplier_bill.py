# tests/test_supplier_bill.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

from datetime import datetime
import pytest
from python_accounting.models import Account, Tax, LineItem, Balance
from python_accounting.transactions import SupplierBill
from python_accounting.exceptions import (
    InvalidMainAccountError,
    InvalidLineItemAccountError,
)


def test_supplier_bill_ledgers(session, entity, currency):
    """Tests supplier bill transaction ledger records"""

    account1 = Account(
        name="test account one",
        account_type=Account.AccountType.PAYABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    account2 = Account(
        name="test account two",
        account_type=Account.AccountType.INVENTORY,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    account3 = Account(
        name="test account three",
        account_type=Account.AccountType.CONTROL,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([account1, account2, account3])
    session.flush()

    transaction = SupplierBill(
        narration="Test transaction one",
        transaction_date=datetime.now(),
        account_id=account1.id,
        entity_id=entity.id,
    )
    session.add(transaction)
    session.commit()

    tax = Tax(
        name="Input Vat",
        code="INPT",
        account_id=account3.id,
        rate=10,
        entity_id=entity.id,
    )
    session.add(tax)
    session.flush()

    line_item1 = LineItem(
        narration="Test line item one",
        account_id=account2.id,
        amount=100,
        tax_id=tax.id,
        entity_id=entity.id,
    )
    session.add(line_item1)
    session.flush()

    transaction.line_items.add(line_item1)
    session.add(transaction)
    session.flush()

    transaction.post(session)
    # Explicit commit: posting no longer commits the session.
    session.commit()

    # Tax entries
    assert transaction.ledgers[0].post_account_id == account1.id
    assert transaction.ledgers[0].folio_account_id == account3.id
    assert transaction.ledgers[0].amount == 10
    assert transaction.ledgers[0].entry_type == Balance.BalanceType.CREDIT

    assert transaction.ledgers[1].post_account_id == account3.id
    assert transaction.ledgers[1].folio_account_id == account1.id
    assert transaction.ledgers[1].amount == 10
    assert transaction.ledgers[1].entry_type == Balance.BalanceType.DEBIT

    # # Line Item entries
    assert transaction.ledgers[2].post_account_id == account1.id
    assert transaction.ledgers[2].folio_account_id == account2.id
    assert transaction.ledgers[2].amount == 100
    assert transaction.ledgers[2].entry_type == Balance.BalanceType.CREDIT

    assert transaction.ledgers[3].post_account_id == account2.id
    assert transaction.ledgers[3].folio_account_id == account1.id
    assert transaction.ledgers[3].amount == 100
    assert transaction.ledgers[3].entry_type == Balance.BalanceType.DEBIT


def test_supplier_bill_validation(session, entity, currency):
    """Tests the validation of supplier bill transactions"""
    account1 = Account(
        name="test account one",
        account_type=Account.AccountType.RECEIVABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    account2 = Account(
        name="test account two",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )

    session.add_all([account1, account2])
    session.flush()

    transaction = SupplierBill(
        narration="Test transaction one",
        transaction_date=datetime.now(),
        account_id=account1.id,
        entity_id=entity.id,
    )
    session.add(transaction)

    with pytest.raises(InvalidMainAccountError) as e:
        session.commit()
    assert str(e.value) == "SupplierBill Transaction main Account be of type Payable."
    account1.account_type = Account.AccountType.PAYABLE
    line_item1 = LineItem(
        narration="Test line item one",
        account_id=account2.id,
        amount=100,
        entity_id=entity.id,
    )
    session.add(line_item1)
    session.flush()

    with pytest.raises(InvalidLineItemAccountError) as e:
        transaction.line_items.add(line_item1)
    assert (
        str(e.value)
        == (
            "SupplierBill Transaction Line Item Account type must\n"
            "         be one of: Operating Expense, Direct Expense, Overhead Expense,"
            " Other Expense, Non Current Asset, Current Asset, Inventory."
        )
    )
