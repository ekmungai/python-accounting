# tests/test_reversal.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""A posted Transaction is corrected with a reversing Journal Entry."""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError

from python_accounting.exceptions import ClosedReportingPeriodError, ReversalError
from python_accounting.models import (
    Account,
    Assignment,
    Currency,
    ExchangeRate,
    LineItem,
    ReportingPeriod,
    Tax,
)
from python_accounting.reports import AgingSchedule, TrialBalance
from python_accounting.transactions import (
    CashSale,
    ClientInvoice,
    ClientReceipt,
    JournalEntry,
    SupplierBill,
)
from python_accounting.utils.ledger_verification import (
    verify_ledger,
    verify_transactions,
)


@pytest.fixture
def accounts(session, entity, currency):
    """The Accounts the documents post to, by name."""
    kinds = Account.AccountType
    records = {
        name: Account(
            name=name,
            account_type=kind,
            currency_id=currency.id,
            entity_id=entity.id,
        )
        for name, kind in {
            "bank": kinds.BANK,
            "client": kinds.RECEIVABLE,
            "supplier": kinds.PAYABLE,
            "sales": kinds.OPERATING_REVENUE,
            "costs": kinds.DIRECT_EXPENSE,
            "tax": kinds.CONTROL,
        }.items()
    }
    session.add_all(records.values())
    session.commit()
    return records


@pytest.fixture
def vat(session, entity, accounts):
    """A Tax of 10%."""
    tax = Tax(
        name="VAT",
        code="VAT",
        rate=Decimal(10),
        account_id=accounts["tax"].id,
        entity_id=entity.id,
    )
    session.add(tax)
    session.commit()
    return tax


@pytest.fixture
def post(session, entity):
    """Returns a function that posts a document with the given Line Items."""

    def post_document(document_type, account, lines, **kwargs):
        items = [
            LineItem(
                narration="Line", amount=Decimal(amount), entity_id=entity.id, **line
            )
            for amount, line in lines
        ]
        session.add_all(items)
        session.flush()
        document = document_type(
            narration="Document",
            transaction_date=datetime.now(),
            account_id=account.id,
            entity_id=entity.id,
            **kwargs,
        )
        session.add(document)
        session.flush()
        document.line_items.update(items)
        session.flush()
        document.post(session)
        session.commit()
        return document

    return post_document


def _balances(session, accounts, local=False) -> dict:
    return {
        name: account.closing_balance(session, local=local)
        for name, account in accounts.items()
        if account.closing_balance(session, local=local) != 0
    }


@pytest.mark.parametrize("inclusive", [True, False])
@pytest.mark.parametrize(
    "document_type, account, line_account",
    [
        (CashSale, "bank", "sales"),
        (ClientInvoice, "client", "sales"),
        (SupplierBill, "supplier", "costs"),
    ],
)
def test_reversing_restores_every_account(
    session, accounts, vat, post, document_type, account, line_account, inclusive
):  # pylint: disable=too-many-positional-arguments
    """Including the tax, for several Line Items and awkward amounts."""
    document = post(
        document_type,
        accounts[account],
        [
            (
                amount,
                {
                    "account_id": accounts[line_account].id,
                    "tax_id": vat.id,
                    "tax_inclusive": inclusive,
                },
            )
            for amount in ("33.3333", "66.67")
        ],
    )
    assert _balances(session, accounts)

    reversal = document.reverse(session, datetime.now())
    session.commit()

    assert not _balances(session, accounts)
    assert isinstance(reversal, JournalEntry)
    assert reversal.reverses_id == document.id
    assert reversal.narration == f"Reversal of {document.transaction_no}"
    assert reversal.amount == document.amount
    assert len(reversal.ledgers) == len(document.ledgers)
    assert {row.tax_id for row in reversal.ledgers} == {
        row.tax_id for row in document.ledgers
    }
    assert document.is_secure(session) and reversal.is_secure(session)
    assert not verify_ledger(session)
    assert not verify_transactions(session)


def test_a_reversed_invoice_is_not_outstanding(session, accounts, post):
    """The reversal clears it, so neither shows in the client's ageing."""
    invoice = post(
        ClientInvoice, accounts["client"], [("100", {"account_id": accounts["sales"].id})]
    )
    reversal = invoice.reverse(session, datetime.now(), "Wrong client")
    session.commit()

    assert reversal.narration == "Wrong client"
    assert invoice.cleared(session) == Decimal(100)
    assert reversal.balance(session) == 0
    schedule = AgingSchedule(session, Account.AccountType.RECEIVABLE)
    assert not any(schedule.balances.values())


@pytest.mark.parametrize("credited", [False, True])
@pytest.mark.parametrize(
    "account, line_account, kind",
    [
        ("client", "sales", Account.AccountType.RECEIVABLE),
        ("supplier", "costs", Account.AccountType.PAYABLE),
    ],
)
def test_a_reversed_journal_entry_is_not_outstanding(
    session, accounts, post, account, line_account, kind, credited
):  # pylint: disable=too-many-positional-arguments
    """On either side of a client or supplier, the entry owed is the one cleared."""
    entry = post(
        JournalEntry,
        accounts[account],
        [("100", {"account_id": accounts[line_account].id})],
        credited=credited,
    )
    reversal = entry.reverse(session, datetime.now())
    session.commit()

    owed = entry if credited == (kind == Account.AccountType.PAYABLE) else reversal
    assert owed.cleared(session) == Decimal(100)
    assert not _balances(session, accounts)
    schedule = AgingSchedule(session, kind)
    assert not any(schedule.balances.values())


def test_a_reversed_receipt_is_used_up(session, accounts, post):
    """It can no longer be assigned, and the invoice it was for is owed again."""
    invoice = post(
        ClientInvoice, accounts["client"], [("100", {"account_id": accounts["sales"].id})]
    )
    receipt = post(
        ClientReceipt, accounts["client"], [("100", {"account_id": accounts["bank"].id})]
    )
    receipt.bulk_assign(session)
    session.commit()
    with pytest.raises(ReversalError, match="part of an Assignment"):
        receipt.reverse(session, datetime.now())
    with pytest.raises(ReversalError, match="part of an Assignment"):
        invoice.reverse(session, datetime.now())

    receipt.unassign(session)
    receipt.reverse(session, datetime.now())
    session.commit()

    assert receipt.balance(session) == 0
    assert invoice.cleared(session) == 0
    assert _balances(session, accounts) == {
        "client": Decimal(100),
        "sales": Decimal(-100),
    }


def test_reversing_a_compound_entry(session, accounts, post):
    """The reversal has Line Items on both sides too."""
    entry = post(
        JournalEntry,
        accounts["bank"],
        [
            ("70", {"account_id": accounts["costs"].id}),
            ("50", {"account_id": accounts["tax"].id}),
            ("20", {"account_id": accounts["sales"].id, "credited": True}),
        ],
        compound=True,
        main_account_amount=Decimal(100),
    )
    reversal = entry.reverse(session, datetime.now())
    session.commit()

    assert reversal.compound
    assert reversal.main_account_amount == Decimal(100)
    assert not _balances(session, accounts)
    assert not verify_transactions(session)


def test_a_reversal_can_be_reversed(session, accounts, post):
    """Reversing by mistake is corrected the same way."""
    sale = post(CashSale, accounts["bank"], [("100", {"account_id": accounts["sales"].id})])
    reversal = sale.reverse(session, datetime.now())
    reversal.reverse(session, datetime.now())
    session.commit()
    assert _balances(session, accounts) == {
        "bank": Decimal(100),
        "sales": Decimal(-100),
    }


def test_a_foreign_invoice_is_reversed_at_its_own_rate(
    session, entity, currency, accounts, post
):
    """A rate changed since leaves no exchange difference."""
    entity.currency_id = currency.id
    entity.multi_currency = True
    euro = Currency(name="Euro", code="EUR", entity_id=entity.id)
    session.add(euro)
    session.flush()
    accounts["foreign"] = Account(
        name="EUR Client",
        account_type=Account.AccountType.RECEIVABLE,
        currency_id=euro.id,
        entity_id=entity.id,
    )
    rate = ExchangeRate(
        currency_id=euro.id,
        rate=Decimal("1.0837"),
        valid_from=datetime.now() - timedelta(days=20),
        entity_id=entity.id,
    )
    session.add_all([accounts["foreign"], rate])
    session.commit()
    invoice = post(
        ClientInvoice,
        accounts["foreign"],
        [
            (amount, {"account_id": accounts["sales"].id})
            for amount in ("33.3333", "11.1111")
        ],
    )
    rate.rate = Decimal("1.2")
    session.commit()

    reversal = invoice.reverse(session, datetime.now())
    session.commit()

    assert reversal.exchange_rate == invoice.exchange_rate == Decimal("1.0837")
    assert not _balances(session, accounts, local=True)
    assert not _balances(session, accounts)


def test_what_cannot_be_reversed(session, accounts, post, tax_document):
    """A draft, a Transaction already reversed, and an earlier date."""
    draft = tax_document(CashSale, [("100", "1", False, None, None)])[0]
    with pytest.raises(ReversalError, match="not posted"):
        draft.reverse(session, datetime.now())

    sale = post(CashSale, accounts["bank"], [("100", {"account_id": accounts["sales"].id})])
    with pytest.raises(ReversalError, match="dated before"):
        sale.reverse(session, sale.transaction_date - timedelta(days=1))

    sale.reverse(session, datetime.now())
    session.commit()
    with pytest.raises(ReversalError, match="already reversed"):
        sale.reverse(session, datetime.now())

    free = post(CashSale, accounts["bank"], [("0", {"account_id": accounts["sales"].id})])
    with pytest.raises(ReversalError, match="nothing was posted"):
        free.reverse(session, datetime.now())


@pytest.mark.usefixtures("late_in_the_year")
def test_reversal_dated_earlier_the_same_day(session, entity, accounts):
    """Midnight reverses an invoice dated later that day; the day before does not."""
    afternoon = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0)
    item = LineItem(
        narration="Line",
        amount=Decimal("100"),
        account_id=accounts["sales"].id,
        entity_id=entity.id,
    )
    invoice = ClientInvoice(
        narration="Invoice",
        transaction_date=afternoon,
        account_id=accounts["client"].id,
        entity_id=entity.id,
    )
    session.add_all([item, invoice])
    session.flush()
    invoice.line_items.update([item])
    session.flush()
    invoice.post(session)
    session.commit()

    midnight = afternoon.replace(hour=0)
    with pytest.raises(ReversalError, match="dated before"):
        invoice.reverse(session, midnight - timedelta(days=1))
    session.rollback()

    reversal = invoice.reverse(session, midnight)
    session.commit()
    assert reversal.transaction_date == midnight
    assert not _balances(session, accounts)


def test_two_reversals_of_a_transaction_cannot_be_stored(
    session, entity, accounts, post
):
    """The database refuses the second of two sessions reversing at once."""
    sale = post(CashSale, accounts["bank"], [("100", {"account_id": accounts["sales"].id})])
    sale.reverse(session, datetime.now())
    session.commit()
    with pytest.raises(IntegrityError):
        session.add(
            JournalEntry(
                narration="Second",
                transaction_date=datetime.now(),
                account_id=accounts["bank"].id,
                reverses_id=sale.id,
                entity_id=entity.id,
            )
        )
        session.flush()


def test_a_reversal_needs_an_open_period(session, entity, accounts, post):
    """It is a Journal Entry like any other."""
    sale = post(CashSale, accounts["bank"], [("100", {"account_id": accounts["sales"].id})])
    entity.reporting_period.status = ReportingPeriod.Status.CLOSED
    session.commit()
    with pytest.raises(ClosedReportingPeriodError):
        sale.reverse(session, datetime.now())


def test_the_trial_balance_after_a_reversal(session, accounts, post):
    """The report has nothing left to show."""
    sale = post(CashSale, accounts["bank"], [("100", {"account_id": accounts["sales"].id})])
    sale.reverse(session, datetime.now())
    session.commit()
    report = TrialBalance(session)
    assert report.balances["debit"] == report.balances["credit"] == 0
    assert not session.query(Assignment).count()
