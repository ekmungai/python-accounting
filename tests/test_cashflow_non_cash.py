# tests/test_cashflow_non_cash.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""The cashflow statement holds cash flows only (IAS 7.28 and 7.43)."""

from datetime import datetime
from decimal import Decimal

import pytest

from python_accounting.models import Account, Tax
from python_accounting.reports import CashflowStatement
from python_accounting.transactions import (
    CashPurchase,
    ClientReceipt,
    ContraEntry,
    JournalEntry,
    SupplierBill,
    SupplierPayment,
)
from python_accounting.utils.retranslation import Retranslation
from tests.test_exchange_differences import (  # pylint: disable=unused-import
    _assign,
    fixture_books,
)
from tests.test_exchange_rates import (  # pylint: disable=unused-import
    YEAR,
    _account,
    _document,
    _rate,
    fixture_eur,
)

pytestmark = pytest.mark.usefixtures("late_in_the_year")

KINDS = Account.AccountType
MARCH, JUNE, JULY = (datetime(YEAR, month, 15) for month in (3, 6, 7))


@pytest.fixture(name="accounts")
def fixture_accounts(session, entity, currency):
    """An Account of each type that matters here, named by its type."""
    accounts = {
        kind.name: _account(session, entity, kind.value, kind, currency)
        for kind in (
            KINDS.BANK,
            KINDS.NON_CURRENT_ASSET,
            KINDS.CONTRA_ASSET,
            KINDS.NON_CURRENT_LIABILITY,
            KINDS.CURRENT_LIABILITY,
            KINDS.CONTROL,
            KINDS.EQUITY,
            KINDS.PAYABLE,
            KINDS.RECEIVABLE,
            KINDS.OVERHEAD_EXPENSE,
            KINDS.DIRECT_EXPENSE,
        )
    }
    session.commit()
    return accounts


def _journal(session, credited, *debited, date=MARCH):
    """Credits the first Account and debits the others."""
    return _document(session, JournalEntry, credited, debited, date=date)


def _flows(session, start=None, end=None):
    """The lines of each section, and the statement, which always agrees with the cashbook."""
    statement = CashflowStatement(session, start, end)
    assert (
        statement.result_amounts["END_CASH_BALANCE"] == statement.result_amounts["CASHBOOK_BALANCE"]
    )
    return statement, {
        section.split("_", maxsplit=1)[0]: statement.balances[section]
        for section in ("OPERATING_CASH_FLOW", "INVESTMENT_CASH_FLOW", "FINANCING_CASH_FLOW")
    }


def test_bought_with_a_loan(session, accounts):
    """Neither section has a cash flow, and the purchase is disclosed."""
    loan, asset = accounts["NON_CURRENT_LIABILITY"], accounts["NON_CURRENT_ASSET"]
    _journal(session, loan, (asset, "500"))
    statement, flows = _flows(session)
    assert flows == {"OPERATING": {}, "INVESTMENT": {}, "FINANCING": {}}
    assert statement.non_cash == [
        {"debit": "Non Current Asset", "credit": "Non Current Liability", "amount": 500}
    ]
    assert "Investing and Financing without Cash" in str(statement)
    assert statement.to_dict()["non_cash"][0]["amount"] == "500.0000"


def test_bought_partly_with_cash(session, accounts):
    """Only the part that was paid is a cash flow."""
    bank, asset = accounts["BANK"], accounts["NON_CURRENT_ASSET"]
    _document(session, CashPurchase, bank, [(asset, "200")], date=MARCH)
    _journal(session, accounts["NON_CURRENT_LIABILITY"], (asset, "300"))
    statement, flows = _flows(session)
    assert flows == {
        "OPERATING": {},
        "INVESTMENT": {"Non Current Assets": -200},
        "FINANCING": {},
    }
    assert statement.non_cash[0]["amount"] == 300


def test_bought_on_credit_and_paid_later(session, accounts):
    """The bill is no cash flow, and the payment is investing in the period it is made."""
    supplier, asset, bank = (accounts[name] for name in ("PAYABLE", "NON_CURRENT_ASSET", "BANK"))
    bill = _document(
        session,
        SupplierBill,
        supplier,
        [(asset, "300"), (accounts["OVERHEAD_EXPENSE"], "100")],
        date=MARCH,
    )
    _, flows = _flows(session, datetime(YEAR, 1, 1), JUNE)
    assert flows["OPERATING"] == {"Net Profit": -100, "Payables": 100}
    assert not flows["INVESTMENT"]

    payment = _document(session, SupplierPayment, supplier, [(bank, "200")], date=JULY)
    _, flows = _flows(session, JUNE, datetime(YEAR, 12, 31))
    assert flows["OPERATING"] == {"Payables": -200}, "nothing tells what it paid for"

    # Half of the bill: 150 for the asset and 50 for the expense.
    _assign(session, payment, bill, "200", JULY)
    _, flows = _flows(session, JUNE, datetime(YEAR, 12, 31))
    assert flows["OPERATING"] == {"Payables": -50}
    assert flows["INVESTMENT"] == {"Non Current Assets": -150}

    _, flows = _flows(session)
    assert flows["OPERATING"] == {"Net Profit": -100, "Payables": 50}
    assert flows["INVESTMENT"] == {"Non Current Assets": -150}


def test_what_is_paid_in_the_period_is_not_listed_as_without_cash(session, accounts):
    """Only the part still owed at the end was bought without cash."""
    supplier, asset, bank = (accounts[name] for name in ("PAYABLE", "NON_CURRENT_ASSET", "BANK"))
    bill = _document(session, SupplierBill, supplier, [(asset, "300")], date=MARCH)
    payment = _document(session, SupplierPayment, supplier, [(bank, "75")], date=MARCH)
    _assign(session, payment, bill, "75", MARCH)
    payment = _document(session, SupplierPayment, supplier, [(bank, "225")], date=JULY)
    _assign(session, payment, bill, "225", JULY)

    statement, flows = _flows(session, datetime(YEAR, 1, 2), JUNE)
    assert flows["INVESTMENT"] == {"Non Current Assets": -75}
    assert [item["amount"] for item in statement.non_cash] == [225]

    statement, flows = _flows(session, datetime(YEAR, 7, 1), datetime(YEAR, 12, 30))
    assert flows["INVESTMENT"] == {"Non Current Assets": -225}
    assert not statement.non_cash

    statement, flows = _flows(session, datetime(YEAR, 1, 2), datetime(YEAR, 12, 30))
    assert flows == {
        "OPERATING": {},
        "INVESTMENT": {"Non Current Assets": -300},
        "FINANCING": {},
    }
    assert not statement.non_cash
    assert "without Cash" not in str(statement)


def test_a_journal_entry_that_pays_from_the_bank(session, accounts):
    """It is investing like a Supplier Payment; one that moves no cash settles nothing."""
    supplier, asset, bank = (accounts[name] for name in ("PAYABLE", "NON_CURRENT_ASSET", "BANK"))
    bill = _document(session, SupplierBill, supplier, [(asset, "300")], date=MARCH)
    paid = _document(
        session, JournalEntry, supplier, [(bank, "200")], date=JUNE, credited=False
    )
    _assign(session, paid, bill, "200", JUNE)
    offset = _document(
        session,
        JournalEntry,
        supplier,
        [(accounts["CURRENT_LIABILITY"], "100")],
        date=JUNE,
        credited=False,
    )
    _assign(session, offset, bill, "100", JUNE)

    statement, flows = _flows(session, datetime(YEAR, 1, 2), datetime(YEAR, 12, 30))
    assert flows["INVESTMENT"] == {"Non Current Assets": -200}
    assert flows["OPERATING"] == {"Payables": -100, "Current Liabilities": 100}
    assert [item["amount"] for item in statement.non_cash] == [100]


def test_part_payments_add_up_to_the_line(session, accounts):
    """Three payments of a third each pay for the whole asset, to the last decimal."""
    supplier, asset, bank = (accounts[name] for name in ("PAYABLE", "NON_CURRENT_ASSET", "BANK"))
    bill = _document(
        session,
        SupplierBill,
        supplier,
        [(asset, "100"), (accounts["OVERHEAD_EXPENSE"], "200")],
        date=MARCH,
    )
    for _ in range(3):
        payment = _document(session, SupplierPayment, supplier, [(bank, "100")], date=JUNE)
        _assign(session, payment, bill, "100", JUNE)

    _, flows = _flows(session, datetime(YEAR, 1, 2), datetime(YEAR, 12, 30))
    assert flows["INVESTMENT"] == {"Non Current Assets": -100}
    assert flows["OPERATING"] == {"Net Profit": -200}


def test_the_tax_on_an_asset_stays_in_operating(session, entity, accounts):
    """The payment covers both, so each gets its part of it."""
    tax = Tax(
        name="VAT",
        code="VAT",
        account_id=accounts["CONTROL"].id,
        rate=Decimal(20),
        entity_id=entity.id,
    )
    session.add(tax)
    session.commit()
    supplier = accounts["PAYABLE"]
    bill = _document(
        session,
        SupplierBill,
        supplier,
        [(accounts["NON_CURRENT_ASSET"], "500", {"tax_id": tax.id})],
        date=MARCH,
    )
    payment = _document(session, SupplierPayment, supplier, [(accounts["BANK"], "600")], date=JULY)
    _assign(session, payment, bill, "600", JULY)
    _, flows = _flows(session)
    assert flows["OPERATING"] == {"Taxation": -100}
    assert flows["INVESTMENT"] == {"Non Current Assets": -500}


def test_an_asset_sold_at_a_loss(session, accounts):
    """
    An asset of 100, depreciated by 40, is sold for 45: the 15 lost was not paid out, so it
    is added back, and the 45 received is investing (IAS 7.20 and 7.16).
    """
    bank, asset, depreciation, expense, loss = (
        accounts[name]
        for name in (
            "BANK",
            "NON_CURRENT_ASSET",
            "CONTRA_ASSET",
            "OVERHEAD_EXPENSE",
            "DIRECT_EXPENSE",
        )
    )
    _document(session, CashPurchase, bank, [(asset, "100")], date=datetime(YEAR, 1, 10))
    _journal(session, depreciation, (expense, "40"))
    _journal(session, asset, (depreciation, "40"), (loss, "15"), (bank, "45"), date=JULY)
    _, flows = _flows(session, JUNE, datetime(YEAR, 12, 31))
    assert flows["OPERATING"] == {"Net Profit": -15, "Non-cash Items": 15}
    assert flows["INVESTMENT"] == {"Non Current Assets": 45}
    statement, flows = _flows(session)
    assert flows["OPERATING"] == {"Net Profit": -55, "Non-cash Items": 15, "Provisions": 40}
    assert flows["INVESTMENT"] == {"Non Current Assets": -55}
    assert not statement.non_cash, "neither financing nor investing without cash"


def test_financing_without_cash(session, accounts):
    """Interest added to a loan, a loan made equity, and its part due within a year."""
    loan = accounts["NON_CURRENT_LIABILITY"]
    _document(session, JournalEntry, loan, [(accounts["BANK"], "1000")], date=MARCH)
    _journal(session, loan, (accounts["OVERHEAD_EXPENSE"], "50"))
    _journal(session, accounts["EQUITY"], (loan, "300"))
    _journal(session, accounts["CURRENT_LIABILITY"], (loan, "200"))
    statement, flows = _flows(session)
    assert flows == {
        "OPERATING": {"Net Profit": -50, "Non-cash Items": 50},
        "INVESTMENT": {},
        "FINANCING": {"Non Current Liabilities": 1000},
    }
    assert sorted(item["amount"] for item in statement.non_cash) == [200, 300]


def test_shares_paid_for_later(session, accounts):
    """The receipt that settles them is financing."""
    client = accounts["RECEIVABLE"]
    issue = _document(
        session, JournalEntry, client, [(accounts["EQUITY"], "80")], date=MARCH, credited=False
    )
    _, flows = _flows(session)
    assert not flows["FINANCING"] and not flows["OPERATING"]
    receipt = _document(session, ClientReceipt, client, [(accounts["BANK"], "80")], date=JULY)
    _assign(session, receipt, issue, "80", JULY)
    _, flows = _flows(session)
    assert flows == {"OPERATING": {}, "INVESTMENT": {}, "FINANCING": {"Equity": 80}}


def test_a_reversed_purchase(session, accounts):
    """The two are both left out."""
    bill = _document(
        session,
        SupplierBill,
        accounts["PAYABLE"],
        [(accounts["NON_CURRENT_ASSET"], "300")],
        date=MARCH,
    )
    bill.reverse(session, JUNE, "Entered twice")
    session.commit()
    statement, flows = _flows(session)
    assert not any(flows.values())
    assert not statement.non_cash


def test_exchange_differences_on_cash(session, entity, currency, eur, books):
    """EUR 100 bought at 1.1 is worth USD 120 at the year's end: the 10 is no cash flow."""
    entity.currency_id = currency.id
    _rate(session, eur, "1.1", datetime(YEAR, 1, 1), datetime(YEAR, 12, 30))
    _rate(session, eur, "1.2", datetime(YEAR, 12, 31))
    session.commit()
    capital = _account(session, entity, "Capital", KINDS.EQUITY, eur)
    _document(session, JournalEntry, capital, [(books["bank"], "100")], date=MARCH)
    end = datetime(YEAR, 12, 31)
    Retranslation(session, end).post(session)
    session.commit()

    statement, flows = _flows(session, datetime(YEAR, 1, 1), end)
    assert flows == {
        "OPERATING": {"Net Profit": 10, "Non-cash Items": -10},
        "INVESTMENT": {},
        "FINANCING": {"Equity": 110},
    }
    assert statement.balances["NET_CASH_FLOW"] == {
        "Beginning Cash Balance": 0,
        "Net Cash Flow": 110,
        "Exchange Differences on Cash": 10,
    }


def test_an_asset_in_another_currency(session, entity, currency, eur, books):
    """Bought for EUR 100 at 1.1 and paid at 1.2: USD 120 was invested."""
    entity.currency_id = currency.id
    asset = _account(session, entity, "Machine", KINDS.NON_CURRENT_ASSET, eur)
    session.commit()
    bill, payment = (
        _document(
            session,
            document,
            books["supplier"],
            [(account, "100")],
            date=date,
            exchange_rate=Decimal(rate),
        )
        for document, account, date, rate in (
            (SupplierBill, asset, MARCH, "1.1"),
            (SupplierPayment, books["bank"], JULY, "1.2"),
        )
    )
    _assign(session, payment, bill, "100", JULY)
    _, flows = _flows(session)
    assert flows["INVESTMENT"] == {"Non Current Assets": -120}
    assert sum(flows["OPERATING"].values()) == 0


def test_moving_cash_between_banks(session, entity, currency, accounts):
    """It is no cash flow of any section."""
    savings = _account(session, entity, "Savings", KINDS.BANK, currency)
    _document(session, ContraEntry, accounts["BANK"], [(savings, "70")], date=MARCH)
    statement, flows = _flows(session)
    assert not any(flows.values())
    assert statement.result_amounts["END_CASH_BALANCE"] == 0
