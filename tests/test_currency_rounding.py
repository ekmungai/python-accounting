# tests/test_currency_rounding.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Amounts are rounded to the decimal places of their Currency, where they are set."""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from python_accounting.exceptions import (
    InvalidDecimalPlacesError,
    UnbalancedTransactionError,
)
from python_accounting.models import (
    Account,
    Balance,
    Currency,
    ExchangeRate,
    LineItem,
)
from python_accounting.transactions import (
    CashSale,
    ClientInvoice,
    ClientReceipt,
    JournalEntry,
)
from python_accounting.utils.ledger_verification import (
    verify_ledger,
    verify_transactions,
)
from python_accounting.utils.retranslation import Retranslation
from python_accounting.utils.rounding import iso_decimal_places


def _tax_posted(document, control) -> list:
    return sorted(
        row.amount for row in document.ledgers if row.post_account_id == control.id
    )


@pytest.mark.parametrize(
    "places, inclusive, tax, total",
    [
        (2, True, "9.09", "100"),
        (2, False, "10", "110"),
        (0, True, "9", "100"),
        (None, True, "9.0909", "100"),
    ],
)
def test_tax_is_rounded_to_the_currency(
    session, currency, tax_document, places, inclusive, tax, total
):  # pylint: disable=too-many-positional-arguments
    """The summary, the Ledgers and the balances all have the rounded amount."""
    currency.decimal_places = places
    session.commit()
    document, control = tax_document(CashSale, [("100", "1", inclusive, "VAT", "10")])
    assert document.tax["total"] == Decimal(tax)
    document.post(session)
    session.commit()

    assert document.decimal_places == places
    assert document.amount == Decimal(total)
    assert _tax_posted(document, control) == [Decimal(tax)]
    assert document.account.closing_balance(session) == Decimal(total)
    assert not verify_transactions(session)


def test_lines_are_rounded_and_add_up(session, currency, tax_document):
    """Three lines of 7 at 0.3333 are 2.33 each, and their taxes sum to the total."""
    currency.decimal_places = 2
    session.commit()
    document, control = tax_document(
        CashSale, [("0.3333", "7", False, "VAT", "16")] * 3
    )
    document.post(session)
    session.commit()

    # 16% of 2.33 is 0.3728; the three together are 1.1184
    assert document.tax["total"] == Decimal("1.12")
    assert _tax_posted(document, control) == [
        Decimal("0.37"),
        Decimal("0.37"),
        Decimal("0.38"),
    ]
    assert document.amount == Decimal("8.11")
    assert document.account.closing_balance(session) == Decimal("8.11")
    assert not verify_transactions(session)


def test_setting_the_places_later_leaves_posted_documents(
    session, currency, tax_document
):
    """They show what was posted, and are reversed with the same amounts."""
    document, control = tax_document(CashSale, [("100", "1", True, "VAT", "10")])
    document.post(session)
    session.commit()
    currency.decimal_places = 2
    session.commit()

    assert document.tax["total"] == Decimal("9.0909")
    assert not verify_transactions(session)
    reversal = document.reverse(session, datetime.now())
    session.commit()
    assert reversal.decimal_places is None
    assert control.closing_balance(session) == 0
    assert not verify_transactions(session)
    assert not verify_ledger(session)


@pytest.mark.parametrize("balanced", [True, False])
def test_compound_entries_balance_once_rounded(session, entity, currency, balanced):
    """The amounts that are posted have to balance, not those before rounding."""
    currency.decimal_places = 2
    bank, rent = (
        Account(
            name=name,
            account_type=kind,
            currency_id=currency.id,
            entity_id=entity.id,
        )
        for name, kind in (
            ("Bank", Account.AccountType.BANK),
            ("Rent", Account.AccountType.OPERATING_EXPENSE),
        )
    )
    session.add_all([bank, rent])
    session.flush()
    lines = [
        LineItem(
            narration="Line", account_id=rent.id, amount=Decimal(amount), entity_id=entity.id
        )
        for amount in (["5.004", "5.004"] if balanced else ["5.005", "5.005"])
    ]
    entry = JournalEntry(
        narration="Compound",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=entity.id,
        compound=True,
        main_account_amount=Decimal(10) if balanced else Decimal("10.01"),
    )
    session.add_all([entry, *lines])
    session.flush()
    entry.line_items.update(lines)
    if not balanced:
        with pytest.raises(UnbalancedTransactionError):
            entry.post(session)
        return
    entry.post(session)
    session.commit()
    assert rent.closing_balance(session) == Decimal(10)
    assert not verify_transactions(session)


@pytest.mark.usefixtures("late_in_the_year")
def test_converted_amounts_are_rounded_to_the_reporting_currency(
    session, entity, currency, post_document
):
    """Invoice, part payments, exchange difference, Balance and retranslation."""
    kinds = Account.AccountType
    entity.currency_id = currency.id
    entity.multi_currency = True
    currency.decimal_places = 2
    yen = Currency(name="Yen", code="JPY", decimal_places=0, entity_id=entity.id)
    session.add(yen)
    session.flush()
    client, other, bank, sales, differences = (
        Account(
            name=name,
            account_type=kind,
            currency_id=currency_id,
            entity_id=entity.id,
        )
        for name, kind, currency_id in (
            ("Client", kinds.RECEIVABLE, yen.id),
            ("Other", kinds.RECEIVABLE, yen.id),
            ("Yen Bank", kinds.BANK, yen.id),
            ("Sales", kinds.OPERATING_REVENUE, currency.id),
            ("Differences", kinds.NON_OPERATING_REVENUE, currency.id),
        )
    )
    session.add_all([client, other, bank, sales, differences])
    session.flush()
    entity.exchange_differences_account_id = differences.id
    now = datetime.now()
    session.add_all(
        ExchangeRate(
            currency_id=yen.id,
            rate=Decimal(rate),
            valid_from=now - timedelta(days=days),
            entity_id=entity.id,
        )
        for days, rate in ((20, "0.00677"), (2, "0.00713"))
    )
    session.commit()

    invoice = post_document(
        ClientInvoice, client, sales, now - timedelta(days=10), "1001"
    )
    assert client.closing_balance(session, local=True) == Decimal("6.78")
    for amount in ("333", "668"):
        receipt = post_document(ClientReceipt, client, bank, now, amount)
        receipt.bulk_assign(session)
        session.commit()
    assert invoice.cleared(session) == Decimal(1001)
    assert client.closing_balance(session, local=True) == 0

    balance = Balance(
        transaction_date=datetime(now.year - 1, 12, 31),
        transaction_type=Balance.BalanceTransactions.CLIENT_INVOICE,
        amount=Decimal(777),
        exchange_rate=Decimal("0.0066"),
        balance_type=Balance.BalanceType.DEBIT,
        account_id=other.id,
        entity_id=entity.id,
    )
    session.add(balance)
    session.commit()
    assert balance.local_amount == Decimal("5.13")
    schedule = other.statement(session, None, None, True)["transactions"]
    assert schedule[0].local_uncleared_amount == Decimal("5.13")
    lines = Retranslation(session, now).lines
    assert {line.account.name: line.retranslated for line in lines}["Other"] == Decimal("5.54")
    for account in (client, other, bank, sales, differences):
        amount = account.closing_balance(session, local=True)
        assert amount == round(Decimal(amount), 2)


@pytest.mark.parametrize(
    "places, rate, local",
    [(0, "1.5", "5"), (2, "1.005", "3.02"), (None, "1.005", "3.015")],
)
def test_a_document_paid_in_full_at_its_rate_leaves_nothing(
    session, entity, currency, places, rate, local
):
    """Its lines are converted as one amount, so the payment clears it in both currencies."""
    kinds = Account.AccountType
    entity.currency_id = currency.id
    entity.multi_currency = True
    currency.decimal_places = places
    euro = Currency(name="Euro", code="EUR", decimal_places=2, entity_id=entity.id)
    session.add(euro)
    session.flush()
    client, bank, sales, costs, differences = (
        Account(name=name, account_type=kind, currency_id=currency_id, entity_id=entity.id)
        for name, kind, currency_id in (
            ("Client", kinds.RECEIVABLE, euro.id),
            ("Euro Bank", kinds.BANK, euro.id),
            ("Sales", kinds.OPERATING_REVENUE, currency.id),
            ("Costs", kinds.DIRECT_EXPENSE, currency.id),
            ("Differences", kinds.NON_OPERATING_REVENUE, currency.id),
        )
    )
    session.add_all([client, bank, sales, costs, differences])
    session.flush()
    entity.exchange_differences_account_id = differences.id
    session.commit()

    def post(document, account, lines, **kwargs):
        items = [
            LineItem(narration="Line", account_id=line_account.id, amount=Decimal(amount),
                     entity_id=entity.id)
            for line_account, amount in lines
        ]
        session.add_all(items)
        session.flush()
        document = document(narration="Document", transaction_date=datetime.now(),
                            account_id=account.id, exchange_rate=Decimal(rate),
                            entity_id=entity.id, **kwargs)
        session.add(document)
        session.flush()
        document.line_items.update(items)
        session.flush()
        document.post(session)
        session.commit()
        return document

    invoice = post(ClientInvoice, client, [(sales, "1.00")] * 3)
    assert client.closing_balance(session, local=True) == Decimal(local)
    receipt = post(ClientReceipt, client, [(bank, "3.00")])
    receipt.bulk_assign(session)
    session.commit()

    assert invoice.cleared(session) == Decimal(3)
    assert client.closing_balance(session) == 0
    assert client.closing_balance(session, local=True) == 0
    assert sales.closing_balance(session, local=True) == -Decimal(local)

    entry = post(JournalEntry, bank, [(costs, "1.00")] * 3, compound=True,
                 main_account_amount=Decimal(3))
    assert entry.contribution(session, bank, local=True) == -Decimal(local)
    assert not verify_ledger(session)
    assert not verify_transactions(session)


@pytest.mark.parametrize("places", [-1, 5, Decimal("1.5")])
def test_invalid_decimal_places(session, currency, places):
    """Amounts are stored with 4 decimal places."""
    currency.decimal_places = places
    with pytest.raises(InvalidDecimalPlacesError):
        session.commit()


def test_iso_decimal_places():
    """Most currencies have cents, some have none or thousandths."""
    assert [iso_decimal_places(code) for code in ("KES", "eur", "JPY", "KWD")] == [
        2,
        2,
        0,
        3,
    ]
