# tests/test_reject_float_amounts.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Regression tests for rejecting float amounts (L2).

Floats are rejected loudly at the validation boundary, with an error
naming the field, rather than being coerced silently: Decimal(float)
would carry the exact binary expansion into the money value, and a
financial library must not guess what a binary float meant. Integers,
strings, and Decimals keep working exactly as today. Coercion through
str is the recorded maintainer alternative, not this branch.
"""

from datetime import datetime
from decimal import Decimal

import pytest
from dateutil.relativedelta import relativedelta

from python_accounting.exceptions import FloatAmountError
from python_accounting.models import (
    Account,
    Assignment,
    Balance,
    Currency,
    ExchangeRate,
    LineItem,
    Tax,
    Transaction,
)
from python_accounting.transactions import (
    CashSale,
    ClientInvoice,
    ClientReceipt,
    JournalEntry,
)


def _account(session, entity, currency, account_type):
    account = Account(
        name="Test Account",
        account_type=account_type,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(account)
    session.flush()
    return account


@pytest.mark.parametrize("amount", [10.5, 100.0, 0.1])
def test_float_line_item_amount_rejected(session, entity, currency, amount):
    """L2: a float LineItem amount raises FloatAmountError naming the
    amount field, at flush (validation) rather than at posting."""
    account = _account(
        session, entity, currency, Account.AccountType.OPERATING_REVENUE
    )
    line_item = LineItem(
        narration="Test line item",
        account_id=account.id,
        amount=amount,
        entity_id=entity.id,
    )
    session.add(line_item)
    with pytest.raises(FloatAmountError) as excinfo:
        session.flush()
    assert "LineItem amount" in str(excinfo.value)


@pytest.mark.parametrize("quantity", [1.5, 2.0])
def test_float_line_item_quantity_rejected(session, entity, currency, quantity):
    """L2: a float LineItem quantity raises FloatAmountError naming
    the quantity field."""
    account = _account(
        session, entity, currency, Account.AccountType.OPERATING_REVENUE
    )
    line_item = LineItem(
        narration="Test line item",
        account_id=account.id,
        amount=100,
        quantity=quantity,
        entity_id=entity.id,
    )
    session.add(line_item)
    with pytest.raises(FloatAmountError) as excinfo:
        session.flush()
    assert "LineItem quantity" in str(excinfo.value)


@pytest.mark.parametrize("rate", [10.5, 10.0])
def test_float_tax_rate_rejected(session, entity, currency, rate):
    """L2: a float Tax rate raises FloatAmountError naming the rate
    field."""
    control = _account(session, entity, currency, Account.AccountType.CONTROL)
    tax = Tax(
        name="Output Vat",
        code="OTPT",
        account_id=control.id,
        rate=rate,
        entity_id=entity.id,
    )
    session.add(tax)
    with pytest.raises(FloatAmountError) as excinfo:
        session.flush()
    assert "Tax rate" in str(excinfo.value)


def test_float_balance_amount_rejected(session, entity, currency):
    """L2: a float Balance amount raises FloatAmountError naming the
    amount field."""
    inventory = _account(
        session, entity, currency, Account.AccountType.INVENTORY
    )
    balance = Balance(
        transaction_date=datetime.now() - relativedelta(years=1),
        transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
        amount=100.5,
        balance_type=Balance.BalanceType.DEBIT,
        account_id=inventory.id,
        entity_id=entity.id,
    )
    session.add(balance)
    with pytest.raises(FloatAmountError) as excinfo:
        session.flush()
    assert "Balance amount" in str(excinfo.value)


@pytest.mark.parametrize("amount", [100, Decimal("100")])
def test_line_item_amount_int_decimal_still_validate(
    session, entity, currency, amount
):
    """L2: int and Decimal LineItem amounts still validate."""
    account = _account(
        session, entity, currency, Account.AccountType.OPERATING_REVENUE
    )
    line_item = LineItem(
        narration="Test line item",
        account_id=account.id,
        amount=amount,
        entity_id=entity.id,
    )
    session.add(line_item)
    session.flush()
    assert line_item.id is not None


@pytest.mark.parametrize("quantity", [2, Decimal("2")])
def test_line_item_quantity_int_decimal_still_validate(
    session, entity, currency, quantity
):
    """L2: int and Decimal LineItem quantities still validate."""
    account = _account(
        session, entity, currency, Account.AccountType.OPERATING_REVENUE
    )
    line_item = LineItem(
        narration="Test line item",
        account_id=account.id,
        amount=100,
        quantity=quantity,
        entity_id=entity.id,
    )
    session.add(line_item)
    session.flush()
    assert line_item.id is not None


@pytest.mark.parametrize("rate", [10, Decimal("10")])
def test_tax_rate_int_decimal_still_validate(session, entity, currency, rate):
    """L2: int and Decimal Tax rates still validate."""
    control = _account(session, entity, currency, Account.AccountType.CONTROL)
    tax = Tax(
        name="Output Vat",
        code="OTPT",
        account_id=control.id,
        rate=rate,
        entity_id=entity.id,
    )
    session.add(tax)
    session.flush()
    assert tax.id is not None


@pytest.mark.parametrize("amount", [100, Decimal("100")])
def test_balance_amount_int_decimal_still_validate(
    session, entity, currency, amount
):
    """L2: int and Decimal Balance amounts still validate."""
    inventory = _account(
        session, entity, currency, Account.AccountType.INVENTORY
    )
    balance = Balance(
        transaction_date=datetime.now() - relativedelta(years=1),
        transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
        amount=amount,
        balance_type=Balance.BalanceType.DEBIT,
        account_id=inventory.id,
        entity_id=entity.id,
    )
    session.add(balance)
    session.flush()
    assert balance.id is not None


def test_string_amount_still_raises_type_error_as_before(
    session, entity, currency
):
    """L2: a str amount still raises TypeError at validation, exactly
    as before this branch. Strings never validated (the `amount < 0`
    comparison cannot compare str with int); this branch does not
    change that -- it only adds the float rejection above, and it does
    not coerce strings silently either."""
    account = _account(
        session, entity, currency, Account.AccountType.OPERATING_REVENUE
    )
    line_item = LineItem(
        narration="Test line item",
        account_id=account.id,
        amount="100",
        entity_id=entity.id,
    )
    session.add(line_item)
    with pytest.raises(TypeError):
        session.flush()


def test_float_exchange_rate_rejected(session, entity, currency):
    """L2: a float ExchangeRate rate raises FloatAmountError naming
    the rate field, as a float Tax rate does."""

    entity.currency_id = currency.id
    entity.multi_currency = True
    session.commit()
    eur = Currency(name="Euros", code="EUR", entity_id=entity.id)
    session.add(eur)
    session.flush()
    rate = ExchangeRate(
        currency_id=eur.id,
        valid_from=datetime.now(),
        rate=1.1,
        entity_id=entity.id,
    )
    session.add(rate)
    with pytest.raises(FloatAmountError) as excinfo:
        session.flush()
    assert "ExchangeRate rate" in str(excinfo.value)


def test_float_balance_exchange_rate_rejected(session, entity, currency):
    """L2: a float exchange_rate set on a Balance raises
    FloatAmountError naming the exchange_rate field."""
    inventory = _account(
        session, entity, currency, Account.AccountType.INVENTORY
    )
    balance = Balance(
        transaction_date=datetime.now() - relativedelta(years=1),
        transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
        amount=100,
        exchange_rate=1.1,
        balance_type=Balance.BalanceType.DEBIT,
        account_id=inventory.id,
        entity_id=entity.id,
    )
    session.add(balance)
    with pytest.raises(FloatAmountError) as excinfo:
        session.flush()
    assert "Balance exchange_rate" in str(excinfo.value)


def test_float_transaction_exchange_rate_rejected(session, entity, currency):
    """L2: a float exchange_rate set on a Transaction raises
    FloatAmountError naming the exchange_rate field."""

    bank = _account(session, entity, currency, Account.AccountType.BANK)
    sale = CashSale(
        narration="Test sale",
        transaction_date=datetime.now(),
        account_id=bank.id,
        exchange_rate=1.1,
        entity_id=entity.id,
    )
    session.add(sale)
    with pytest.raises(FloatAmountError) as excinfo:
        session.flush()
    assert "CashSale exchange_rate" in str(excinfo.value)


def test_float_main_account_amount_rejected(session, entity, currency):
    """L2: a float main_account_amount on a compound Journal Entry
    raises FloatAmountError naming the field, rather than the balance
    check comparing the float with the Line Item amounts and reporting
    the entry as unbalanced."""

    bank = _account(session, entity, currency, Account.AccountType.BANK)
    client = _account(session, entity, currency, Account.AccountType.RECEIVABLE)
    line_item = LineItem(
        narration="Test line",
        account_id=client.id,
        amount=Decimal("0.1"),
        credited=True,
        entity_id=entity.id,
    )
    session.add(line_item)
    session.flush()
    journal_entry = JournalEntry(
        narration="Test journal",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=entity.id,
        compound=True,
        credited=False,
        main_account_amount=0.1,
    )
    journal_entry.line_items.add(line_item)
    session.add(journal_entry)
    with pytest.raises(FloatAmountError) as excinfo:
        session.flush()
    assert "JournalEntry main_account_amount" in str(excinfo.value)


def test_float_assignment_amount_rejected(
    session, entity, currency, post_document
):
    """L2: a float Assignment amount raises FloatAmountError naming the
    amount field, rather than being stored."""

    bank = _account(session, entity, currency, Account.AccountType.BANK)
    client = _account(session, entity, currency, Account.AccountType.RECEIVABLE)
    revenue = _account(
        session, entity, currency, Account.AccountType.OPERATING_REVENUE
    )
    invoice = post_document(ClientInvoice, client, revenue, datetime.now(), "100")
    receipt = post_document(ClientReceipt, client, bank, datetime.now(), "100")
    assignment = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt.id,
        assigned_id=invoice.id,
        assigned_type=invoice.__class__.__name__,
        amount=0.1,
        entity_id=entity.id,
    )
    # An Assignment is validated when it is added to the session.
    with pytest.raises(FloatAmountError) as excinfo:
        session.add(assignment)
    assert "Assignment amount" in str(excinfo.value)
