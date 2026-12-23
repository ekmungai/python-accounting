# tests/test_configurable_precision.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Regression tests for configurable amount precision (M7, issue #46 and #47).

DECIMAL(13, 4) held at most 999,999,999.9999, so one billion could not be
stored. The precision is configurable: `[database] amount_precision` in
`config.toml` and `amount_type()` in `python_accounting.models.base`.
The default is now 19 digits (15 integer digits, 4 decimals), chosen
below the 28-digit Decimal context so sums are not rounded silently.
One billion stores exactly at the default.

Note on SQLite: SQLite does not enforce DECIMAL precision, so the
store-and-read-back test passes on SQLite whatever the column type.
The column-type assertions are the gate; the round-trip test proves
one billion survives the Python/SQLite path exactly, and on MySQL and
PostgreSQL, which enforce DECIMAL precision, it proves the widened
default columns hold it.
"""
from datetime import datetime
from decimal import Decimal

import pytest

from python_accounting.config import config
from python_accounting.models import (
    Account,
    Assignment,
    Balance,
    Ledger,
    LineItem,
    Tax,
    Transaction,
)
from python_accounting.models.base import amount_type
from python_accounting.transactions import CashSale

AMOUNT_COLUMNS = [
    (Transaction, "main_account_amount"),
    (Balance, "amount"),
    (Ledger, "amount"),
    (LineItem, "quantity"),
    (LineItem, "amount"),
    (Assignment, "amount"),
]


def test_default_precision_is_decimal_19_4():
    """The shipped default is DECIMAL(19, 4) and every amount column reads it.

    Tax.rate stays DECIMAL(13, 4): it is a rate, not an amount.
    """
    assert config.database["amount_precision"] == 19
    for model, column in AMOUNT_COLUMNS:
        column_type = model.__table__.c[column].type
        assert (column_type.precision, column_type.scale) == (19, 4), (
            model.__name__,
            column,
        )
    rate_type = Tax.__table__.c["rate"].type
    assert (rate_type.precision, rate_type.scale) == (13, 4)


def test_amount_type_honours_configured_precision():
    """A configured precision is what amount_type() returns.

    Column definitions call amount_type() at import time, so changing
    the global config after import does not rebuild columns that
    already exist (the documented import-order rule); the helper
    itself reads the current setting.
    """
    original = config.database["amount_precision"]
    try:
        config.database["amount_precision"] = 25
        column_type = amount_type()
        assert (column_type.precision, column_type.scale) == (25, 4)
        for bad in (4, 29, True, "25"):
            config.database["amount_precision"] = bad
            with pytest.raises(ValueError):
                amount_type()
    finally:
        config.database["amount_precision"] = original


def test_one_billion_stores_and_reads_back_exactly(
    session, entity, currency, post_document
):
    """One billion stores exactly at the default precision.

    DECIMAL(19, 4) holds 1,000,000,000 with room to spare. Under the
    old 13-digit default this overflowed on MySQL and PostgreSQL,
    which enforce DECIMAL precision.
    """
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
    session.add_all([bank, sales])
    session.flush()

    document = post_document(CashSale, bank, sales, datetime.now(), "1000000000")
    assert document.amount == Decimal("1000000000")
    amounts = [
        ledger.amount
        for ledger in document.ledgers
        if ledger.post_account_id == bank.id
    ]
    assert amounts == [Decimal("1000000000")]
    assert session.get(LineItem, next(iter(document.line_items)).id).amount == Decimal(
        "1000000000"
    )
