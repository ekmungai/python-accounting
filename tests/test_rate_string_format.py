# tests/test_rate_string_format.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Regression tests for the tax rate string (L4).

The rate string is formatted from a Decimal in both cases, pinned to
two decimal places: an int rate of 10 and the same rate loaded from
the database as Decimal both render as "10.00%". Before this fix the
int rate rendered as "10%" in the session and "10.00%" after reload.
"""

from datetime import datetime
from decimal import Decimal

from python_accounting.models import Account, LineItem, Tax
from python_accounting.transactions import CashSale


def _document_with_int_rate(session, entity, currency):
    """A CashSale with one line taxed at an int rate of 10, flushed
    but not committed, so the Tax still holds the int rate in memory
    exactly as it was passed."""
    bank = Account(
        name="Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    sales = Account(
        name="Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    control = Account(
        name="Control",
        account_type=Account.AccountType.CONTROL,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([bank, sales, control])
    session.flush()
    tax = Tax(
        name="Output Vat",
        code="OTPT",
        account_id=control.id,
        rate=10,
        entity_id=entity.id,
    )
    session.add(tax)
    session.flush()
    document = CashSale(
        narration="Test cash sale",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=entity.id,
    )
    session.add(document)
    session.flush()
    line_item = LineItem(
        narration="Test line item",
        account_id=sales.id,
        amount=Decimal("100"),
        tax_id=tax.id,
        entity_id=entity.id,
    )
    session.add(line_item)
    session.flush()
    document.line_items.add(line_item)
    session.flush()
    return document, tax


def test_int_rate_renders_two_decimal_places(session, entity, currency):
    """L4: an int rate of 10 renders as "10.00%", not "10%". The tax
    still holds the int in memory here (flushed, not committed), so
    this is the in-session case."""
    document, tax = _document_with_int_rate(session, entity, currency)
    assert type(tax.rate) is int
    assert document.tax["taxes"]["OTPT"]["rate"] == "10.00%"


def test_decimal_rate_renders_identical_string(session, entity, currency):
    """L4: the same rate loaded from the database as Decimal renders
    the identical string "10.00%". After commit and reload the rate
    comes back as a Decimal, and the string must not change."""
    document, tax = _document_with_int_rate(session, entity, currency)
    session.commit()
    session.expire_all()
    tax = session.get(Tax, tax.id)
    assert type(tax.rate) is Decimal
    document = session.get(CashSale, document.id)
    assert document.tax["taxes"]["OTPT"]["rate"] == "10.00%"


def test_fractional_rate_renders_two_decimal_places(session, entity, currency):
    """L4: a fractional rate renders pinned to two decimal places
    (12.5% renders as "12.50%", not "12.5%")."""
    document, tax = _document_with_int_rate(session, entity, currency)
    tax.rate = Decimal("12.5")
    session.flush()
    assert document.tax["taxes"]["OTPT"]["rate"] == "12.50%"
