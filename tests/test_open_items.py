# tests/test_open_items.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Journal Entries as open items: in schedules, ageing, Assignments and bulk assignment.

A receivable or payable can be recorded by a Journal Entry on either side of the entry,
and by a compound one. What counts is what was posted to the Account (#112).
"""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from python_accounting.exceptions import (
    CompoundTransactionAssignmentError,
    InvalidAssignmentAccountError,
    InvalidClearanceEntryTypeError,
    OverclearanceError,
)
from python_accounting.models import Account, LineItem
from python_accounting.reports import AgingSchedule
from python_accounting.transactions import (
    ClientInvoice,
    ClientReceipt,
    JournalEntry,
    SupplierPayment,
)
from tests.test_exchange_differences import (  # pylint: disable=unused-import
    _assign,
    fixture_books,
)
from tests.test_exchange_rates import (  # pylint: disable=unused-import
    YEAR,
    _account,
    _document,
    fixture_eur,
)

pytestmark = pytest.mark.usefixtures("late_in_the_year")

KINDS = Account.AccountType
MARCH, JUNE, JULY = (datetime(YEAR, month, 15) for month in (3, 6, 7))


@pytest.fixture(name="accounts")
def fixture_accounts(session, entity, currency):
    """Two clients, a supplier, a bank, sales and rent, in one currency."""
    return {
        name: _account(session, entity, name, kind, currency)
        for name, kind in (
            ("client", KINDS.RECEIVABLE),
            ("other", KINDS.RECEIVABLE),
            ("supplier", KINDS.PAYABLE),
            ("bank", KINDS.BANK),
            ("sales", KINDS.OPERATING_REVENUE),
            ("rent", KINDS.OVERHEAD_EXPENSE),
        )
    }


def _schedule(session, account, date=None):
    return [
        (row, row.cleared_amount, row.uncleared_amount)
        for row in account.statement(session, None, date, True)["transactions"]
    ]


def _aged(session, kind, date=None):
    return sum(AgingSchedule(session, kind, date).balances.values())


def _compound(session, account, amount, lines, credited=False, date=MARCH):
    """Posts a compound Journal Entry with lines of (account, amount, credited)."""
    entry = JournalEntry(
        narration="Compound",
        transaction_date=date,
        account_id=account.id,
        compound=True,
        credited=credited,
        main_account_amount=Decimal(amount),
        entity_id=account.entity_id,
    )
    items = [
        LineItem(
            narration="Line",
            account_id=line.id,
            amount=Decimal(value),
            credited=side,
            entity_id=account.entity_id,
        )
        for line, value, side in lines
    ]
    session.add_all([entry, *items])
    session.flush()
    entry.line_items.update(items)
    session.flush()
    entry.post(session)
    session.commit()
    return entry


def test_a_receivable_on_a_line_item_is_listed_and_cleared(session, accounts):
    """The entry credits Sales, its main Account, and debits the client."""
    client = accounts["client"]
    entry = _document(
        session, JournalEntry, accounts["sales"], [(client, "100")], date=MARCH
    )
    assert _schedule(session, client) == [(entry, 0, 100)]
    assert _aged(session, KINDS.RECEIVABLE) == client.closing_balance(session) == 100

    receipt = _document(
        session, ClientReceipt, client, [(accounts["bank"], "130")], date=JUNE
    )
    with pytest.raises(OverclearanceError):
        _assign(session, receipt, entry, "101", JUNE)
    session.rollback()
    _assign(session, receipt, entry, "40", JUNE)
    assert _schedule(session, client) == [(entry, 40, 60)]
    assert _aged(session, KINDS.RECEIVABLE, MARCH) == 100

    receipt.bulk_assign(session)
    session.commit()
    assert not _schedule(session, client)
    assert receipt.balance(session) == 30


def test_a_payable_on_a_line_item_is_listed_and_cleared(session, accounts):
    """The entry debits Rent and credits the supplier."""
    supplier = accounts["supplier"]
    entry = _document(
        session,
        JournalEntry,
        accounts["rent"],
        [(supplier, "70")],
        date=MARCH,
        credited=False,
    )
    assert _schedule(session, supplier) == [(entry, 0, 70)]
    assert _aged(session, KINDS.PAYABLE) == 70
    payment = _document(
        session, SupplierPayment, supplier, [(accounts["bank"], "70")], date=JUNE
    )
    payment.bulk_assign(session)
    session.commit()
    assert _aged(session, KINDS.PAYABLE) == 0


def test_an_entry_that_credits_a_receivable_is_not_owed(session, accounts):
    """Writing off 30 with the client on a Line Item was listed as 30 more owed."""
    client = accounts["client"]
    invoice = _document(
        session, ClientInvoice, client, [(accounts["sales"], "100")], date=MARCH
    )
    write_off = _document(
        session,
        JournalEntry,
        accounts["rent"],
        [(client, "30")],
        date=JUNE,
        credited=False,
    )
    assert _schedule(session, client) == [(invoice, 0, 100)]
    receipt = _document(
        session, ClientReceipt, client, [(accounts["bank"], "30")], date=JUNE
    )
    with pytest.raises(InvalidClearanceEntryTypeError):
        _assign(session, receipt, write_off, "30", JUNE)


def test_an_entry_on_two_clients_is_open_on_each(session, accounts):
    """Each client is aged at its own amount and cleared by its own receipts."""
    client, other, bank = accounts["client"], accounts["other"], accounts["bank"]
    entry = _document(
        session,
        JournalEntry,
        accounts["sales"],
        [(client, "100"), (other, "40")],
        date=MARCH,
    )
    schedule = AgingSchedule(session, KINDS.RECEIVABLE)
    assert sum(schedule.balances.values()) == 140
    assert [sum(account.balances.values()) for account in schedule.accounts] == [100, 40]

    receipts = [
        _document(session, ClientReceipt, account, [(bank, "100")], date=JUNE)
        for account in (client, other)
    ]
    _assign(session, receipts[0], entry, "100", JUNE)
    assert _schedule(session, other) == [(entry, 0, 40)]
    with pytest.raises(OverclearanceError):
        _assign(session, receipts[1], entry, "41", JUNE)
    session.rollback()
    _assign(session, receipts[1], entry, "40", JUNE)
    assert _aged(session, KINDS.RECEIVABLE) == 0


def test_a_debt_moved_to_another_client(session, accounts):
    """The entry pays the first client's invoice and is owed by the second."""
    client, other = accounts["client"], accounts["other"]
    invoice = _document(
        session, ClientInvoice, client, [(accounts["sales"], "100")], date=MARCH
    )
    transfer = _document(session, JournalEntry, client, [(other, "100")], date=JUNE)
    _assign(session, transfer, invoice, "100", JUNE)
    assert not _schedule(session, client)
    assert _schedule(session, other) == [(transfer, 0, 100)]

    receipt = _document(
        session, ClientReceipt, other, [(accounts["bank"], "100")], date=JULY
    )
    receipt.bulk_assign(session)
    session.commit()
    assert _aged(session, KINDS.RECEIVABLE) == 0


def test_a_compound_entry_is_open_for_what_it_posted(session, accounts):
    """A sale of 100 with 60 paid at once leaves 40, not the 100 of the document."""
    client, bank, sales = accounts["client"], accounts["bank"], accounts["sales"]
    entry = _compound(
        session, client, "40", [(bank, "60", False), (sales, "100", True)]
    )
    assert _schedule(session, client) == [(entry, 0, 40)]
    receipt = _document(session, ClientReceipt, client, [(bank, "50")], date=JUNE)
    receipt.bulk_assign(session)
    session.commit()
    assert not _schedule(session, client)
    assert receipt.balance(session) == 10


def test_a_compound_entry_cannot_pay(session, accounts):
    """It can be cleared, but not assigned."""
    client, sales = accounts["client"], accounts["sales"]
    invoice = _document(session, ClientInvoice, client, [(sales, "100")], date=MARCH)
    entry = _compound(
        session, client, "50", [(accounts["bank"], "50", False)], credited=True
    )
    with pytest.raises(CompoundTransactionAssignmentError):
        _assign(session, entry, invoice, "50", JUNE)


def test_an_entry_not_posted_to_the_account_is_refused(session, accounts):
    """A receipt clears only what was posted to its own client."""
    entry = _document(
        session, JournalEntry, accounts["sales"], [(accounts["other"], "100")], date=MARCH
    )
    receipt = _document(
        session, ClientReceipt, accounts["client"], [(accounts["bank"], "100")], date=JUNE
    )
    with pytest.raises(InvalidAssignmentAccountError):
        _assign(session, receipt, entry, "100", JUNE)


@pytest.mark.parametrize("compound", [False, True])
def test_a_reversed_entry_is_not_outstanding(session, accounts, compound):
    """From the date of the reversal, and owed again once the reversal is reversed."""
    client, bank, sales = accounts["client"], accounts["bank"], accounts["sales"]
    if compound:
        entry = _compound(
            session, client, "40", [(bank, "60", False), (sales, "100", True)]
        )
    else:
        entry = _document(session, JournalEntry, sales, [(client, "40")], date=MARCH)
    receipt = _document(session, ClientReceipt, client, [(bank, "40")], date=JULY)
    reversal = entry.reverse(session, JUNE)
    session.commit()

    assert _schedule(session, client, JUNE - timedelta(days=1)) == [(entry, 0, 40)]
    assert not _schedule(session, client)
    with pytest.raises(OverclearanceError):
        _assign(session, receipt, entry, "40", JULY)
    session.rollback()

    again = reversal.reverse(session, JULY)
    session.commit()
    assert _schedule(session, client) == [(again, 0, 40)]
    _assign(session, receipt, again, "40", JULY)
    assert not _schedule(session, client)


def test_reversing_an_entry_that_credited_a_receivable(session, accounts):
    """The write-off and its reversal cancel: neither is owed."""
    client = accounts["client"]
    write_off = _document(
        session,
        JournalEntry,
        accounts["rent"],
        [(client, "30")],
        date=MARCH,
        credited=False,
    )
    write_off.reverse(session, JUNE)
    session.commit()
    assert not _schedule(session, client)


def test_a_foreign_entry_on_a_line_item(session, books):
    """Cleared at another rate, the difference is posted and the Account clears."""
    client = books["client"]
    entry = _document(
        session,
        JournalEntry,
        books["bank"],
        [(client, "100")],
        date=MARCH,
        exchange_rate=Decimal("1.1"),
    )
    assert _schedule(session, client) == [(entry, 0, 100)]
    row = client.statement(session, None, None, True)["transactions"][0]
    assert row.local_uncleared_amount == 110
    receipt = _document(
        session,
        ClientReceipt,
        client,
        [(books["bank"], "100")],
        date=JUNE,
        exchange_rate=Decimal("1.2"),
    )
    _assign(session, receipt, entry, "30", JUNE)
    _assign(session, receipt, entry, "70", JUNE)
    assert client.closing_balance(session) == 0
    assert client.closing_balance(session, local=True) == 0
    assert books["exchange"].closing_balance(session) == -10


def test_a_foreign_entry_on_a_client_in_the_reporting_currency(
    session, entity, currency, books
):
    """EUR 100 at 1.1 lent from the bank is USD 110 owed by a client billed in USD."""
    client = _account(session, entity, "USD Client", KINDS.RECEIVABLE, currency)
    bank = _account(session, entity, "USD Bank", KINDS.BANK, currency)
    entry = _document(
        session,
        JournalEntry,
        books["bank"],
        [(client, "100")],
        date=MARCH,
        exchange_rate=Decimal("1.1"),
    )
    assert _schedule(session, client) == [(entry, 0, 110)]
    row = client.statement(session, None, None, True)["transactions"][0]
    assert row.local_uncleared_amount == 110
    receipt = _document(session, ClientReceipt, client, [(bank, "110")], date=JUNE)
    _assign(session, receipt, entry, "110", JUNE)
    assert not _schedule(session, client)
    assert books["exchange"].closing_balance(session) == 0
