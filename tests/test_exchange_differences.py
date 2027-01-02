# tests/test_exchange_differences.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Tests for realised exchange differences on Assignments (#66).

The Entity reports in USD. When an Assignment clears a EUR invoice or
bill with a payment at a different rate, the difference is posted as a
Journal Entry in USD, from the control Account to the Entity's exchange
differences Account, so the control Account clears in USD as it does in
EUR. The expected figures follow the sibling projects' tests.
"""
from datetime import datetime
from decimal import Decimal

import pytest

from python_accounting.exceptions import (
    ExchangeDifferenceDateError,
    InvalidAssignmentDateError,
    InvalidAssignmentCurrencyError,
    InvalidExchangeDifferencesAccountError,
    MissingExchangeDifferencesAccountError,
    PostedExchangeDifferenceError,
)
from python_accounting.models import (
    Account,
    Assignment,
    Balance,
    ReportingPeriod,
    Transaction,
)
from python_accounting.transactions import (
    ClientInvoice,
    ClientReceipt,
    JournalEntry,
    SupplierBill,
    SupplierPayment,
)
from python_accounting.utils.ledger_verification import verify_ledger
from tests.test_exchange_rates import (  # pylint: disable=unused-import
    _account,
    _document,
    fixture_eur,
)


@pytest.fixture(name="books")
def fixture_books(session, entity, currency, eur):
    """EUR control and bank Accounts, USD revenue and expense, and the
    exchange differences Account set on the Entity."""
    exchange = _account(
        session,
        entity,
        "Exchange differences",
        Account.AccountType.NON_OPERATING_REVENUE,
        currency,
    )
    entity.exchange_differences_account_id = exchange.id
    session.commit()
    return {
        "client": _account(session, entity, "Client", Account.AccountType.RECEIVABLE, eur),
        "supplier": _account(session, entity, "Supplier", Account.AccountType.PAYABLE, eur),
        "bank": _account(session, entity, "EUR Bank", Account.AccountType.BANK, eur),
        "revenue": _account(
            session, entity, "Sales", Account.AccountType.OPERATING_REVENUE, currency
        ),
        "expense": _account(
            session, entity, "Purchases", Account.AccountType.OPERATING_EXPENSE, currency
        ),
        "exchange": exchange,
    }


def _assign(session, payment, cleared, amount, assignment_date=None):
    assignment = Assignment(
        assignment_date=assignment_date or datetime.now(),
        transaction_id=payment.id,
        assigned_id=cleared.id,
        assigned_type=cleared.__class__.__name__,
        amount=Decimal(amount),
        entity_id=payment.entity_id,
    )
    session.add(assignment)
    session.commit()
    return assignment


def _sale(session, books, invoice_rate, receipt_rate, amount="100"):
    invoice = _document(
        session,
        ClientInvoice,
        books["client"],
        [(books["revenue"], amount)],
        exchange_rate=Decimal(invoice_rate),
    )
    receipt = _document(
        session,
        ClientReceipt,
        books["client"],
        [(books["bank"], amount)],
        exchange_rate=Decimal(receipt_rate),
    )
    return invoice, receipt


def test_receivable_gain(session, books):
    """A EUR 100 invoice at 1.1 received at 1.2 gains USD 10: the client
    is debited 10 and the exchange differences Account credited 10."""
    invoice, receipt = _sale(session, books, "1.1", "1.2")
    assignment = _assign(session, receipt, invoice, "100")

    assert assignment.exchange_difference(session) == -10
    journal = session.get(Transaction, assignment.exchange_difference_id)
    assert journal.transaction_type == Transaction.TransactionType.JOURNAL_ENTRY
    assert journal.currency_id == books["exchange"].entity.currency_id
    assert journal.exchange_rate == 1
    assert journal.is_posted

    assert books["client"].closing_balance(session) == 0
    assert books["client"].closing_balance(session, local=True) == 0
    assert books["exchange"].closing_balance(session) == -10
    assert not verify_ledger(session)


def test_receivable_loss(session, books):
    """Received at a lower rate, the difference is a loss."""
    invoice, receipt = _sale(session, books, "1.2", "1.1")
    _assign(session, receipt, invoice, "100")
    assert books["client"].closing_balance(session, local=True) == 0
    assert books["exchange"].closing_balance(session) == 10


@pytest.mark.parametrize(
    "bill_rate, payment_rate, expected", [("1.2", "1.1", -5), ("1.1", "1.2", 5)]
)
def test_payable(session, books, bill_rate, payment_rate, expected):
    """A EUR 50 bill paid at a lower rate gains, at a higher rate loses."""
    bill = _document(
        session,
        SupplierBill,
        books["supplier"],
        [(books["expense"], "50")],
        exchange_rate=Decimal(bill_rate),
    )
    payment = _document(
        session,
        SupplierPayment,
        books["supplier"],
        [(books["bank"], "50")],
        exchange_rate=Decimal(payment_rate),
    )
    _assign(session, payment, bill, "50")
    assert books["supplier"].closing_balance(session) == 0
    assert books["supplier"].closing_balance(session, local=True) == 0
    assert books["exchange"].closing_balance(session) == expected


def test_partial_clearance(session, books):
    """Clearing 40 of 100 posts the difference on 40 only; the rest stays
    at the invoice's rate."""
    invoice, receipt = _sale(session, books, "1.1", "1.2", amount="100")
    _assign(session, receipt, invoice, "40")
    assert books["exchange"].closing_balance(session) == -4
    # 60 EUR left at 1.1 on the invoice, 60 EUR unassigned at 1.2 on the receipt.
    assert books["client"].closing_balance(session) == 0
    assert books["client"].closing_balance(session, local=True) == -6


def test_opening_balance_cleared(session, entity, books):
    """A EUR opening Balance at 1.05 received at 1.1 gains USD 5."""
    balance = Balance(
        transaction_date=datetime(datetime.now().year - 1, 12, 31),
        transaction_type=Balance.BalanceTransactions.CLIENT_INVOICE,
        amount=Decimal(100),
        balance_type=Balance.BalanceType.DEBIT,
        account_id=books["client"].id,
        exchange_rate=Decimal("1.05"),
        entity_id=entity.id,
    )
    session.add(balance)
    session.commit()
    receipt = _document(
        session,
        ClientReceipt,
        books["client"],
        [(books["bank"], "100")],
        exchange_rate=Decimal("1.1"),
    )
    _assign(session, receipt, balance, "100")
    assert books["exchange"].closing_balance(session) == -5
    assert books["client"].closing_balance(session, local=True) == 0


def test_same_rate_posts_nothing(session, books):
    """No difference, no Journal Entry."""
    invoice, receipt = _sale(session, books, "1.1", "1.1")
    assignment = _assign(session, receipt, invoice, "100")
    assert assignment.exchange_difference_id is None
    assert books["exchange"].closing_balance(session) == 0


def test_bulk_assign_posts_differences(session, books):
    """Assignments made by bulk_assign get their differences posted too."""
    invoice, receipt = _sale(session, books, "1.1", "1.2")
    receipt.bulk_assign(session)
    session.commit()
    assert invoice.cleared(session) == 100
    assert books["exchange"].closing_balance(session) == -10


def test_missing_exchange_differences_account(session, entity, books):
    """A difference with no Account to post it to refuses the Assignment."""
    entity.exchange_differences_account_id = None
    session.commit()
    invoice, receipt = _sale(session, books, "1.1", "1.2")
    with pytest.raises(MissingExchangeDifferencesAccountError):
        _assign(session, receipt, invoice, "100")
    session.rollback()
    assert not session.query(Assignment).all()


def test_exchange_differences_account_must_be_non_operating_revenue(
    session, entity, books
):
    """The Account must be Non Operating Revenue in the reporting currency."""
    entity.exchange_differences_account_id = books["revenue"].id
    session.commit()
    invoice, receipt = _sale(session, books, "1.1", "1.2")
    with pytest.raises(InvalidExchangeDifferencesAccountError):
        _assign(session, receipt, invoice, "100")


def test_posted_difference_freezes_the_assignment(session, books):
    """Once its difference is posted, the Assignment can be neither changed
    nor deleted: the difference is in the hash-chained Ledger."""
    invoice, receipt = _sale(session, books, "1.1", "1.2")
    assignment = _assign(session, receipt, invoice, "100")

    assignment.amount = Decimal(50)
    with pytest.raises(PostedExchangeDifferenceError):
        session.commit()
    session.rollback()

    with pytest.raises(PostedExchangeDifferenceError):
        session.delete(assignment)


def test_reporting_currency_journal_entry(session, entity, books):
    """A Journal Entry in the reporting currency on a EUR Account changes
    only its USD balance, and can be neither assigned nor cleared."""
    invoice = _document(
        session,
        ClientInvoice,
        books["client"],
        [(books["revenue"], "100")],
        exchange_rate=Decimal("1.1"),
    )
    journal = _document(
        session,
        JournalEntry,
        books["client"],
        [(books["exchange"], "3")],
        currency_id=entity.currency_id,
    )
    assert journal.currency_id == entity.currency_id
    assert books["client"].closing_balance(session) == 100
    assert books["client"].closing_balance(session, local=True) == 107

    with pytest.raises(InvalidAssignmentCurrencyError):
        _assign(session, journal, invoice, "3")


def test_full_clearance_clears_the_rounding(session, books):
    """The invoice's Ledger rows are rounded line by line: three lines of
    EUR 33.3333, 33.3333 and 33.3334 at 1.00005 are USD 100.0051, not
    100.0050. Cleared in full by a receipt at 1.0, the difference takes the
    invoice's posted amount, so the client clears in USD to the last place."""
    invoice = _document(
        session,
        ClientInvoice,
        books["client"],
        [(books["revenue"], a) for a in ("33.3333", "33.3333", "33.3334")],
        exchange_rate=Decimal("1.00005"),
    )
    receipt = _document(
        session,
        ClientReceipt,
        books["client"],
        [(books["bank"], "100")],
        exchange_rate=Decimal("1.0"),
    )
    assignment = _assign(session, receipt, invoice, "100")
    assert assignment.exchange_difference(session) == Decimal("0.0051")
    assert books["exchange"].closing_balance(session) == Decimal("0.0051")
    assert books["client"].closing_balance(session, local=True) == 0


def test_partial_clearances_add_up_to_the_posted_amounts(session, books):
    """Two receipts at 1.00005 clear three invoices at 1.1 in four
    Assignments; the ones that use up an invoice or a receipt take what is
    left of it, so the client clears in USD once everything is matched."""
    invoices = [
        _document(
            session,
            ClientInvoice,
            books["client"],
            [(books["revenue"], a) for a in lines],
            exchange_rate=Decimal("1.1"),
        )
        for lines in (("10.0001", "10.0001"), ("30.0003",), ("33.3331", "16.6664"))
    ]
    receipts = [
        _document(
            session,
            ClientReceipt,
            books["client"],
            [(books["bank"], amount)],
            exchange_rate=Decimal("1.00005"),
        )
        for amount in ("40.0003", "59.9997")
    ]
    _assign(session, receipts[0], invoices[0], "20.0002")
    _assign(session, receipts[0], invoices[1], "20.0001")
    _assign(session, receipts[1], invoices[1], "10.0002")
    _assign(session, receipts[1], invoices[2], "49.9995")
    assert books["client"].closing_balance(session) == 0
    assert books["client"].closing_balance(session, local=True) == 0


@pytest.mark.usefixtures("late_in_the_year")
@pytest.mark.parametrize("case", ["period start", "no period", "closed period"])
def test_assignment_date_must_take_a_journal_entry(session, entity, books, case):
    """The difference is dated on the Assignment date, so an Assignment with a
    difference is refused, before anything is written, on a date no Journal
    Entry can take. At equal rates the date is still refused: it is
    before the invoice, in no Reporting Period, or in a closed one."""
    year = datetime.now().year
    if case == "period start":
        date = ReportingPeriod.get_period(session, datetime.now()).interval()["start"]
    elif case == "no period":
        date = datetime(year + 3, 6, 1)
    else:
        period = ReportingPeriod(
            calendar_year=year - 1, period_count=2, entity_id=entity.id
        )
        session.add(period)
        session.flush()
        period.status = ReportingPeriod.Status.CLOSED
        session.commit()
        date = datetime(year - 1, 6, 1)
    invoice, receipt = _sale(session, books, "1.1", "1.2")
    with pytest.raises(ExchangeDifferenceDateError):
        _assign(session, receipt, invoice, "100", date)
    session.rollback()
    assert not session.query(Assignment).all()
    assert books["exchange"].closing_balance(session) == 0

    invoice, receipt = _sale(session, books, "1.1", "1.1")
    with pytest.raises(InvalidAssignmentDateError):
        _assign(session, receipt, invoice, "100", date)
    session.rollback()
