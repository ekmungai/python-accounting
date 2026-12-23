# tests/test_bulk_assign_dates.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Regression tests for bulk assignment dates (M9).

Before this fix bulk_assign stamped assignments with today, chose targets
as at today, and measured uncleared amounts over all time, so a receipt
dated 1 January and bulk assigned today was invisible to a 30 June ageing
schedule, and a receipt could clear invoices dated after itself.
"""
from datetime import datetime
from decimal import Decimal

from python_accounting.models import Account, Assignment
from python_accounting.transactions import ClientInvoice, ClientReceipt


def _accounts(session, entity, currency):
    account = Account(
        name="Test customer",
        account_type=Account.AccountType.RECEIVABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    revenue = Account(
        name="Test revenue",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    bank = Account(
        name="Test bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([account, revenue, bank])
    session.flush()
    return account, revenue, bank


def test_receipt_bulk_assigned_on_its_own_date(
    session, entity, currency, post_document
):
    """M9: a receipt dated 10 January bulk assigned today is stamped
    10 January and clears the invoice as at 30 June."""
    year = datetime.now().year
    account, revenue, bank = _accounts(session, entity, currency)
    invoice = post_document(
        ClientInvoice, account, revenue, datetime(year, 1, 2), "100"
    )
    receipt = post_document(
        ClientReceipt, account, bank, datetime(year, 1, 10), "100"
    )

    receipt.bulk_assign(session)

    assignments = receipt.assignments(session)
    assert len(assignments) == 1
    assert assignments[0].assignment_date == datetime(year, 1, 10)
    assert assignments[0].amount == Decimal("100")
    assert invoice.cleared(session, end_date=datetime(year, 6, 30)) == Decimal(
        "100"
    )
    schedule = account.statement(session, None, datetime(year, 6, 30), True)
    assert not schedule["transactions"]
    assert schedule["uncleared_amount"] == 0


def test_receipt_cannot_clear_a_later_invoice(
    session, entity, currency, post_document
):
    """M9: a receipt dated 10 January cannot clear an invoice dated
    1 March, even though the invoice predates today."""
    year = datetime.now().year
    account, revenue, bank = _accounts(session, entity, currency)
    invoice = post_document(
        ClientInvoice, account, revenue, datetime(year, 3, 1), "100"
    )
    receipt = post_document(
        ClientReceipt, account, bank, datetime(year, 1, 10), "100"
    )

    receipt.bulk_assign(session)

    assert not receipt.assignments(session)
    assert invoice.cleared(session) == 0


def test_future_reservation_caps_bulk_assignment_as_at_receipt_date(
    session, entity, currency, post_document
):
    """M9: a future-dated reservation still consumes lifetime capacity, so
    a receipt dated before it assigns only the lifetime-remaining amount,
    stamped with the receipt date. The as-at measure agrees with the
    reports: as at 10 January the invoice shows 40 cleared, and in
    lifetime terms it is exactly fully cleared (60 + 40), never overcleared."""
    year = datetime.now().year
    account, revenue, bank = _accounts(session, entity, currency)
    invoice = post_document(
        ClientInvoice, account, revenue, datetime(year, 1, 2), "100"
    )
    first_receipt = post_document(
        ClientReceipt, account, bank, datetime(year, 2, 15), "60"
    )
    session.add(
        Assignment(
            assignment_date=datetime(year, 2, 15),
            transaction_id=first_receipt.id,
            assigned_id=invoice.id,
            assigned_type=ClientInvoice.__name__,
            entity_id=entity.id,
            amount=Decimal("60"),
        )
    )
    session.flush()
    second_receipt = post_document(
        ClientReceipt, account, bank, datetime(year, 1, 10), "100"
    )

    second_receipt.bulk_assign(session)

    assignments = second_receipt.assignments(session)
    assert len(assignments) == 1
    assert assignments[0].amount == Decimal("40")
    assert assignments[0].assignment_date == datetime(year, 1, 10)
    assert invoice.cleared(session, end_date=datetime(year, 1, 10)) == Decimal(
        "40"
    )
    assert invoice.cleared(session) == Decimal("100")
