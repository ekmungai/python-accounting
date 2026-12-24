# tests/test_posted_records.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Records that posted Transactions and closed periods rely on cannot be changed."""

from datetime import datetime
from decimal import Decimal

import pytest
from dateutil.relativedelta import relativedelta
from sqlalchemy import event, func, select

from python_accounting.exceptions import (
    ClosedReportingPeriodError,
    HangingTransactionsError,
    PostedRecordError,
    PostedTransactionError,
    UnavailableAccountError,
    UnbalancedTransactionError,
)
from python_accounting.models import (
    Account,
    Balance,
    Currency,
    Entity,
    Ledger,
    LineItem,
    ReportingPeriod,
    Tax,
)
from python_accounting.transactions import CashSale, ClientInvoice, JournalEntry
from python_accounting.utils.ledger_verification import verify_ledger


@pytest.fixture
def sale(session, tax_document):
    """A posted cash sale of 100 with 10% tax."""
    document = tax_document(CashSale, [("100", "1", False, "VAT", "10")])[0]
    document.post(session)
    session.commit()
    return document


@pytest.fixture
def draft(tax_document):
    """A cash sale of 100 with 10% tax that is not posted."""
    return tax_document(CashSale, [("100", "1", False, "VAT", "10")])[0]


def _account(session, entity, currency, name, account_type):
    account = Account(
        name=name,
        account_type=account_type,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(account)
    session.flush()
    return account


def _line(session, account, amount, **kwargs):
    line = LineItem(
        narration="Line",
        account_id=account.id,
        amount=Decimal(amount),
        entity_id=account.entity_id,
        **kwargs,
    )
    session.add(line)
    session.flush()
    return line


def _journal(session, bank, lines, amount):
    """An unposted compound Journal Entry crediting the bank with the amount."""
    journal = JournalEntry(
        narration="Compound entry",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=bank.entity_id,
        compound=True,
        main_account_amount=Decimal(amount),
    )
    session.add(journal)
    session.flush()
    for line in lines:
        journal.line_items.add(line)
    session.flush()
    return journal


@pytest.fixture
def journal(session, entity, currency):
    """A posted compound Journal Entry, whose Ledgers carry no Line Item."""
    bank = _account(session, entity, currency, "Bank", Account.AccountType.BANK)
    rent = _account(
        session, entity, currency, "Rent", Account.AccountType.OPERATING_EXPENSE
    )
    lines = [_line(session, rent, "60"), _line(session, rent, "40")]
    document = _journal(session, bank, lines, "100")
    document.post(session)
    session.commit()
    return document


# Ledgers


@pytest.mark.parametrize("method", ["delete", "destroy"])
def test_a_ledger_cannot_be_deleted(session, sale, method):
    """Removing one side of an entry would leave the books unbalanced."""
    with pytest.raises(PostedTransactionError):
        getattr(session, method)(sale.ledgers[0])
    session.rollback()

    assert len(sale.ledgers) == 4
    assert sale.is_secure(session)


def test_destroying_checks_what_deleting_does(session, sale):
    """A posted Transaction and its Account can be neither deleted nor destroyed."""
    with pytest.raises(PostedTransactionError):
        session.destroy(sale)
    with pytest.raises(HangingTransactionsError):
        session.destroy(sale.account)


def test_a_draft_can_be_deleted_and_destroyed(session, draft):
    """Records with nothing posted are recycled as before."""
    assert session.delete(draft)
    assert session.destroy(draft)


# Line Items


@pytest.mark.parametrize(
    "field, value",
    [
        ("amount", Decimal(150)),
        ("quantity", Decimal(2)),
        ("credited", False),
        ("tax_inclusive", True),
        ("tax_id", None),
        ("transaction_id", None),
    ],
)
def test_a_posted_line_item_cannot_be_changed(session, sale, field, value):
    """The document would no longer show what was posted."""
    (line,) = sale.line_items
    setattr(line, field, value)
    with pytest.raises(PostedTransactionError) as error:
        session.commit()
    assert field in str(error.value)
    session.rollback()

    assert sale.amount == Decimal(110)


def test_a_posted_line_item_cannot_change_account(session, sale):
    """Neither through the id nor through the relationship."""
    (line,) = sale.line_items
    other = session.scalars(select(Account).where(Account.name == "Purchases")).one()
    session.commit()

    line.account_id = other.id
    with pytest.raises(PostedTransactionError):
        session.commit()
    session.rollback()

    line.account = other
    with pytest.raises(PostedTransactionError):
        session.commit()


def test_a_posted_line_item_can_change_its_narration(session, sale):
    """The narration is not an amount, and setting the same values changes nothing."""
    (line,) = sale.line_items
    line.narration = "Better description"
    line.amount = Decimal(100)
    session.commit()
    assert line.narration == "Better description"


def test_a_line_item_cannot_name_a_posted_transaction(session, sale):
    """A Line Item given the id of a posted Transaction would change its amount."""
    (line,) = sale.line_items
    line_account = line.account
    with pytest.raises(PostedTransactionError):
        _line(session, line_account, "50", credited=True, transaction_id=sale.id)
    session.rollback()

    loose = _line(session, line_account, "50", credited=True)
    session.commit()
    loose.transaction_id = sale.id
    with pytest.raises(PostedTransactionError):
        session.commit()


def test_line_items_of_a_posted_compound_entry(session, journal):
    """They are protected too, though the Ledgers do not name them."""
    line = next(iter(journal.line_items))
    with pytest.raises(HangingTransactionsError):
        session.delete(line)
    line.amount = Decimal(1)
    with pytest.raises(PostedTransactionError):
        session.commit()


def test_a_draft_line_item_can_be_changed(session, draft):
    """Drafts stay editable."""
    (line,) = draft.line_items
    line.amount = Decimal(200)
    session.commit()
    draft.post(session)
    session.commit()
    assert draft.account.closing_balance(session) == Decimal(220)


# Accounts and Taxes


def test_an_account_with_transactions_keeps_its_type(session, sale):
    """Changing the type would move past amounts to another statement."""
    sale.account.account_type = Account.AccountType.OPERATING_EXPENSE
    with pytest.raises(PostedRecordError) as error:
        session.commit()
    assert "account_type of the Account" in str(error.value)


def test_an_account_with_transactions_keeps_its_currency(session, entity, sale):
    """Its Ledgers are in the currency they were posted in."""
    euro = Currency(name="Euro", code="EUR", entity_id=entity.id)
    session.add(euro)
    session.commit()
    sale.account.currency_id = euro.id
    with pytest.raises(PostedRecordError):
        session.commit()


def test_an_account_with_transactions_can_be_renamed(session, sale):
    """Only what the reports rely on is fixed."""
    sale.account.name = "Main Bank"
    sale.account.account_type = Account.AccountType.BANK
    session.commit()
    assert sale.account.name == "Main Bank"


def test_an_unused_account_can_change_type(session, entity, currency):
    """An Account can be corrected until something is posted to it."""
    account = _account(session, entity, currency, "New", Account.AccountType.BANK)
    session.commit()
    account.account_type = Account.AccountType.CURRENT_ASSET
    session.commit()
    assert account.account_type == Account.AccountType.CURRENT_ASSET


@pytest.mark.parametrize("field", ["rate", "account_id"])
def test_a_posted_tax_cannot_be_changed(session, entity, currency, sale, field):
    """A new rate would change the tax and total shown on posted documents."""
    (line,) = sale.line_items
    if field == "rate":
        line.tax.rate = Decimal(20)
    else:
        line.tax.account_id = _account(
            session, entity, currency, "Other Tax", Account.AccountType.CONTROL
        ).id
    with pytest.raises(PostedRecordError) as error:
        session.commit()
    assert f"{field} of the Tax" in str(error.value)
    session.rollback()

    assert sale.amount == Decimal(110)


def test_an_unposted_tax_can_be_changed(session, draft):
    """A draft posts with the rate its Tax has at the time."""
    (line,) = draft.line_items
    line.tax.rate = Decimal(20)
    session.commit()
    assert draft.amount == Decimal(120)


# Balances


@pytest.fixture
def last_year(session, entity):
    """The previous Reporting Period, still open for adjustments."""
    current = entity.reporting_period
    current.period_count = 2
    session.flush()
    period = ReportingPeriod(
        calendar_year=current.calendar_year - 1,
        period_count=1,
        status=ReportingPeriod.Status.ADJUSTING,
        entity_id=entity.id,
    )
    session.add(period)
    session.commit()
    return period


@pytest.fixture
def balance(session, entity, currency, last_year):
    """An opening Balance of 100 in last year's Reporting Period."""
    receivable = _account(
        session, entity, currency, "Client", Account.AccountType.RECEIVABLE
    )
    record = Balance(
        transaction_date=last_year.interval()["start"] - relativedelta(days=5),
        transaction_type=ClientInvoice(
            account_id=receivable.id, entity_id=entity.id
        ).transaction_type,
        amount=Decimal(100),
        balance_type=Balance.BalanceType.DEBIT,
        account_id=receivable.id,
        entity_id=entity.id,
    )
    session.add(record)
    session.flush()
    record.reporting_period_id = last_year.id
    session.commit()
    return record


def test_an_account_with_a_balance_keeps_its_type(session, balance):
    """An opening Balance counts as use, though it has no Ledgers."""
    balance.account.account_type = Account.AccountType.BANK
    with pytest.raises(PostedRecordError):
        session.commit()


def test_a_balance_in_a_closed_period(session, balance, last_year, entity):
    """It cannot be changed, moved out or deleted: the period's figures are final."""
    last_year.status = ReportingPeriod.Status.CLOSED
    session.commit()

    balance.amount = Decimal(500)
    with pytest.raises(ClosedReportingPeriodError):
        session.commit()
    session.rollback()

    balance.reporting_period_id = entity.reporting_period.id
    with pytest.raises(ClosedReportingPeriodError):
        session.commit()
    session.rollback()

    with pytest.raises(ClosedReportingPeriodError):
        session.delete(balance)

    balance.reference = "INV-1"
    session.commit()
    assert balance.amount == Decimal(100)


def test_a_balance_cannot_move_into_a_closed_period(session, balance, last_year, entity):
    """Nor can one from an open period be added to it."""
    balance.reporting_period_id = entity.reporting_period.id
    session.commit()
    last_year.status = ReportingPeriod.Status.CLOSED
    session.commit()

    balance.reporting_period_id = last_year.id
    with pytest.raises(ClosedReportingPeriodError):
        session.commit()


def test_a_balance_cannot_be_restored_into_a_closed_period(session, balance, last_year):
    """One deleted while its period was open stays deleted once the period closes."""
    session.delete(balance)
    session.commit()
    last_year.status = ReportingPeriod.Status.CLOSED
    session.commit()

    with pytest.raises(ClosedReportingPeriodError):
        session.restore(balance)
    session.rollback()
    assert balance.deleted_at is not None


def test_an_account_with_a_deleted_balance_keeps_its_type(session, balance):
    """The Balance could be restored onto an Account of another type."""
    session.delete(balance)
    session.commit()

    balance.account.account_type = Account.AccountType.BANK
    with pytest.raises(PostedRecordError):
        session.commit()


def test_a_balance_in_an_open_period(session, balance):
    """It can be corrected and deleted until the period closes."""
    balance.amount = Decimal(500)
    session.commit()
    assert balance.local_amount == Decimal(500)
    assert session.delete(balance)


# Posting


def test_a_draft_cannot_be_posted_into_a_period_closed_since(session, entity, draft):
    """A draft saved with its rate set has nothing left to validate but its period."""
    draft.exchange_rate = Decimal(1)
    session.commit()
    entity.reporting_period.status = ReportingPeriod.Status.CLOSED
    session.commit()

    with pytest.raises(ClosedReportingPeriodError):
        draft.post(session)
    session.rollback()
    assert session.scalar(select(func.count(Ledger.id))) == 0


def test_a_compound_entry_unbalanced_since_it_was_saved(session, entity, currency):
    """A Line Item changed after its entry was saved is counted when it posts."""
    bank = _account(session, entity, currency, "Bank", Account.AccountType.BANK)
    rent = _account(
        session, entity, currency, "Rent", Account.AccountType.OPERATING_EXPENSE
    )
    line = _line(session, rent, "100")
    document = _journal(session, bank, [line], "100")
    document.exchange_rate = Decimal(1)
    session.commit()

    line.amount = Decimal(90)
    session.commit()
    with pytest.raises(UnbalancedTransactionError):
        document.post(session)


@pytest.fixture
def other_entity(session, entity):
    """Another Entity, with an Account and a Tax."""
    other = Entity(name="Other Entity")
    session.add(other)
    session.flush()
    session.entity = other
    currency = Currency(name="US Dollars", code="USD", entity_id=other.id)
    session.add(currency)
    session.flush()
    sales = _account(
        session, other, currency, "Sales", Account.AccountType.OPERATING_REVENUE
    )
    control = _account(session, other, currency, "Tax", Account.AccountType.CONTROL)
    tax = Tax(
        name="VAT",
        code="VAT",
        rate=Decimal(10),
        account_id=control.id,
        entity_id=other.id,
    )
    session.add(tax)
    session.commit()
    ids = {"account_id": sales.id, "tax_id": tax.id}
    session.entity = entity
    return ids


@pytest.mark.parametrize("field", ["account_id", "tax_id"])
def test_line_items_use_records_of_their_own_entity(
    session, entity, currency, other_entity, field
):
    """An Account or Tax of another Entity cannot be posted to."""
    bank = _account(session, entity, currency, "Bank", Account.AccountType.BANK)
    rent = _account(
        session, entity, currency, "Rent", Account.AccountType.OPERATING_EXPENSE
    )
    line = _line(session, rent, "100")
    setattr(line, field, other_entity[field])
    document = JournalEntry(
        narration="Entry",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=entity.id,
    )
    session.add(document)
    session.flush()
    document.line_items.add(line)
    with pytest.raises(UnavailableAccountError) as error:
        session.flush()
    assert str(other_entity[field]) in str(error.value)


def test_a_draft_cannot_be_posted_to_an_account_deleted_since(session, draft):
    """Its Ledgers would be left out of every report."""
    (line,) = draft.line_items
    session.delete(line.account)
    session.commit()
    with pytest.raises(UnavailableAccountError):
        draft.post(session)


def test_a_compound_entry_with_many_line_items(session, entity, currency):
    """The number of Line Items is not bound by Python's recursion limit."""
    bank = _account(session, entity, currency, "Bank", Account.AccountType.BANK)
    rent = _account(
        session, entity, currency, "Rent", Account.AccountType.OPERATING_EXPENSE
    )
    lines = [
        LineItem(
            narration="Line",
            account_id=rent.id,
            amount=Decimal(1),
            entity_id=entity.id,
        )
        for _ in range(600)
    ]
    session.add_all(lines)
    session.flush()
    document = _journal(session, bank, lines, "600")
    document.post(session)
    session.commit()

    assert len(document.ledgers) == 1200
    assert rent.closing_balance(session) == Decimal(600)
    assert bank.closing_balance(session) == Decimal(-600)
    assert not verify_ledger(session)


def test_editing_draft_line_items_asks_once_if_posted(session, tax_document):
    """Line Items edited together read no stored values, and ask about their
    Transaction once."""
    document = tax_document(CashSale, [("10", "1", False, "VAT", "10")] * 20)[0]
    session.commit()
    for line_item in document.line_items:
        assert line_item.amount == Decimal(10)  # loaded before it is changed
        line_item.amount = Decimal(11)

    statements = []
    engine = session.get_bind()

    def count(_, __, statement, *___):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        session.flush()
    finally:
        event.remove(engine, "before_cursor_execute", count)

    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 1
    assert document.amount == Decimal(242)
