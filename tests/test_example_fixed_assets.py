# tests/test_example_fixed_assets.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""The fixed asset register in examples/ works, and shows how to build on the library."""

from calendar import monthrange
from datetime import datetime
from decimal import Decimal

import pytest

from examples.fixed_assets import FixedAsset, depreciate, dispose, register
from python_accounting.models import Account
from python_accounting.reports import BalanceSheet, CashflowStatement
from python_accounting.transactions import CashPurchase
from python_accounting.utils.ledger_verification import (
    verify_ledger,
    verify_transactions,
)
from tests.test_exchange_rates import YEAR, _account, _document

KINDS = Account.AccountType


@pytest.fixture(name="accounts")
def fixture_accounts(session, entity, currency):
    """The Accounts a register needs."""
    currency.decimal_places = 2
    accounts = {
        name: _account(session, entity, name, kind, currency)
        for name, kind in {
            "bank": KINDS.BANK,
            "machines": KINDS.NON_CURRENT_ASSET,
            "depreciation": KINDS.CONTRA_ASSET,
            "expense": KINDS.OVERHEAD_EXPENSE,
            "gain": KINDS.NON_OPERATING_REVENUE,
            "loss": KINDS.OTHER_EXPENSE,
        }.items()
    }
    session.commit()
    return accounts


@pytest.fixture(name="machine")
def fixture_machine(session, entity, accounts):
    """Bought on 10 January for 1000, worth 100 after 7 months: 128.571... a month."""
    _document(
        session,
        CashPurchase,
        accounts["bank"],
        [(accounts["machines"], "1000")],
        date=datetime(YEAR, 1, 10),
    )
    machine = FixedAsset(
        name="Machine",
        available_from=datetime(YEAR, 1, 10),
        cost=1000,
        residual_value=100,
        useful_life=7,
        asset_account_id=accounts["machines"].id,
        depreciation_account_id=accounts["depreciation"].id,
        expense_account_id=accounts["expense"].id,
        entity_id=entity.id,
    )
    session.add(machine)
    session.commit()
    return machine


def _month(month):
    """The end of the month, when it is depreciated."""
    return datetime(YEAR, month, monthrange(YEAR, month)[1], 23, 59, 59)


def _dispose(session, accounts, machine, proceeds):
    journals = dispose(
        session,
        machine,
        _month(4),
        gain_account_id=accounts["gain"].id,
        loss_account_id=accounts["loss"].id,
        proceeds=Decimal(proceeds),
        proceeds_account_id=accounts["bank"].id,
    )
    session.commit()
    return journals


def test_depreciation(session, accounts, machine):
    """It catches up, is not posted twice, and ends at the residual value."""
    amounts = [
        sum(journal.amount for journal in depreciate(session, _month(month)))
        for month in (1, 2, 2, 5, 12, 12)
    ]
    session.commit()
    assert amounts == [
        Decimal("128.57"),
        Decimal("128.57"),
        0,
        Decimal("385.72"),
        Decimal("257.14"),
        0,
    ]
    (line,) = register(session, _month(12))
    assert line.asset is machine
    assert line.carrying_amount == 100
    assert register(session, _month(3))[0].accumulated == Decimal("257.14")
    assert accounts["depreciation"].closing_balance(session, _month(12)) == -900
    assert not verify_ledger(session) and not verify_transactions(session)


def test_a_reversed_charge_is_posted_again(session, machine):
    """The register reads the Ledger, so it knows."""
    journal = depreciate(session, _month(1))[0]
    journal.reverse(session, datetime(YEAR, 2, 1))
    session.commit()
    assert machine.accumulated(session, _month(2)) == 0
    journal = depreciate(session, _month(2))[0]
    assert journal.amount == Decimal("257.14")


@pytest.mark.parametrize(
    "proceeds, result", [("700", "85.71"), ("500", "-114.29"), ("614.29", "0"), ("0", "-614.29")]
)
def test_disposal(session, accounts, machine, proceeds, result):
    """The asset leaves the books, the proceeds are investing, and the result is not cash."""
    depreciate(session, _month(3))
    _dispose(session, accounts, machine, proceeds)
    end = _month(12)
    assert accounts["machines"].closing_balance(session, end) == 0
    assert accounts["depreciation"].closing_balance(session, end) == 0
    booked = [accounts[name].closing_balance(session, end) for name in ("gain", "loss")]
    assert -sum(booked) == Decimal(result)
    assert not register(session, end)
    assert register(session, _month(3))[0].carrying_amount == Decimal("614.29")

    cash = CashflowStatement(session, end_date=end)
    assert cash.totals["OPERATING_CASH_FLOW"] == 0
    assert cash.totals["INVESTMENT_CASH_FLOW"] == Decimal(proceeds) - 1000
    sheet = BalanceSheet(session, end).result_amounts
    assert sheet["NET_ASSETS"] == sheet["TOTAL_EQUITY"]
    with pytest.raises(ValueError, match="was disposed of"):
        _dispose(session, accounts, machine, proceeds)


def test_a_disposed_asset_is_not_depreciated(session, accounts, machine):
    """Not for a month before the disposal that is run late, and not when it is named."""
    depreciate(session, _month(2))
    _dispose(session, accounts, machine, "700")
    assert not depreciate(session, _month(3)), "March, run after the disposal in April"
    assert not depreciate(session, _month(6), assets=[machine])
    session.commit()
    assert accounts["depreciation"].closing_balance(session, _month(12)) == 0
    # What March would have charged is in the result instead: 700 less 742.86.
    assert accounts["loss"].closing_balance(session, _month(12)) == Decimal("42.86")


def test_a_disposal_before_depreciation_already_posted(session, accounts, machine):
    """It would leave that depreciation on the books without its asset."""
    depreciate(session, _month(5))
    session.commit()
    with pytest.raises(ValueError, match="was posted after"):
        dispose(
            session,
            machine,
            _month(3),
            gain_account_id=accounts["gain"].id,
            loss_account_id=accounts["loss"].id,
        )
    assert machine.disposed_on is None


def test_proceeds_need_an_account(session, accounts, machine):
    """Said before anything is posted."""
    with pytest.raises(ValueError, match="need an Account"):
        dispose(
            session,
            machine,
            _month(4),
            gain_account_id=accounts["gain"].id,
            loss_account_id=accounts["loss"].id,
            proceeds=Decimal(700),
        )
    assert machine.disposed_on is None


def test_a_disposal_undone(session, accounts, machine):
    """Reversed and marked as in use, the asset is depreciated again."""
    depreciate(session, _month(3))
    for journal in _dispose(session, accounts, machine, "500"):
        journal.reverse(session, _month(4))
    machine.disposed_on = None
    session.commit()
    (line,) = register(session, _month(4))
    assert line.carrying_amount == Decimal("614.29")
    journal = depreciate(session, _month(4))[0]
    assert journal.amount == Decimal("128.58")  # 514.29 for four months, less 385.71
    assert accounts["machines"].closing_balance(session, _month(4)) == 1000


@pytest.mark.parametrize(
    "field, value, message",
    [
        ("useful_life", 0, "useful life"),
        ("residual_value", 1001, "residual value"),
        ("asset_account_id", "bank", "Non Current Asset"),
        ("expense_account_id", "gain", "Overhead Expense"),
    ],
)
def test_validation(  # pylint: disable=too-many-positional-arguments
    session, accounts, machine, field, value, message
):
    """The session calls the model's validate before saving it."""
    setattr(machine, field, accounts[value].id if value in accounts else value)
    with pytest.raises(ValueError, match=message):
        session.commit()
