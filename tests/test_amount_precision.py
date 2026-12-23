# tests/test_amount_precision.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""The precision of amount columns is configurable, and defaults to the existing schema."""

import re
import subprocess
import sys

import pytest

from python_accounting.models import Ledger, LineItem, Transaction, Balance, Assignment

SCRIPT = """
from python_accounting.config import config
config.database["amount_precision"] = {precision}
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable
from python_accounting.models import Ledger, LineItem, Transaction, Balance, Assignment, Tax
for column in (Ledger.amount, LineItem.amount, LineItem.quantity,
               Transaction.main_account_amount, Balance.amount, Assignment.amount):
    print(column.type.precision, column.type.scale)
print("tax", Tax.rate.type.precision)
print(CreateTable(Ledger.__table__).compile(dialect=postgresql.dialect()))
"""


def _run(precision) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", SCRIPT.format(precision=precision)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_default_precision_is_19_digits():
    """Without configuration the amount columns hold 19 digits with 4 decimals."""
    for column in (
        Ledger.amount,
        LineItem.amount,
        LineItem.quantity,
        Transaction.main_account_amount,
        Balance.amount,
        Assignment.amount,
    ):
        assert (column.type.precision, column.type.scale) == (19, 4)


def test_configured_precision_applies_to_amounts():
    """A precision set before the models are imported applies to every amount column."""
    result = _run(28)
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert lines[:6] == ["28 4"] * 6
    assert lines[6] == "tax 13"  # a rate, not an amount
    assert re.search(r"\bamount (NUMERIC|DECIMAL)\(28, 4\)", result.stdout)


def test_largest_precision_amounts_can_be_hashed():
    """At the largest precision, a Ledger amount with every integer digit used can be hashed."""
    script = """
from datetime import datetime
from decimal import Decimal
from sqlalchemy import create_engine
from python_accounting.config import config
config.database["amount_precision"] = 28
from python_accounting.models import Base, Balance, Ledger
engine = create_engine("sqlite://")
Base.metadata.create_all(engine)
ledger = Ledger(id=1, transaction_date=datetime(2026, 1, 1), amount=Decimal("9" * 24 + ".9999"),
                entry_type=Balance.BalanceType.DEBIT, entity_id=1, transaction_id=1,
                currency_id=1, post_account_id=1, folio_account_id=1)
with engine.connect() as connection:
    print(len(ledger.get_hash(connection)))
"""
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "64"


@pytest.mark.parametrize("precision", ["'28'", 4, 29, 39, True])
def test_invalid_precision_is_refused(precision):
    """A precision that is not a whole number from 5 to 38 is refused when the models load."""
    result = _run(precision)
    assert result.returncode != 0
    assert "amount_precision" in result.stderr
