# tests/test_transaction_tax_inclusive.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

from decimal import Decimal, localcontext

import pytest
from sqlalchemy import select

from python_accounting.models import Balance, Ledger
from python_accounting.transactions import CashPurchase, CashSale


@pytest.mark.parametrize("document_type", [CashSale, CashPurchase])
@pytest.mark.parametrize(
    "amount,quantity,inclusive,rate,expected_tax,expected_amount",
    [
        ("40", "2.5", False, "10", "10", "110"),
        ("44", "2.5", True, "10", "10", "110"),
        ("18", "2", True, "12.5", "4", "36"),
        ("100.025", "2.5", True, "0.025", "0.0625", "250.0625"),
        ("0", "2.5", True, "10", "0", "0"),
    ],
)
def test_transaction_tax_matches_simple_posting(
    session, tax_document, document_type, amount, quantity, inclusive, rate,
    expected_tax, expected_amount,
):
    document, control = tax_document(
        document_type, [(amount, quantity, inclusive, "TAX", rate)]
    )
    expected = {
        "total": Decimal(expected_tax),
        "taxes": {
            "TAX": {
                "name": "TAX",
                "rate": f"{round(Decimal(rate), 2)}%",
                "amount": Decimal(expected_tax),
            }
        },
    }
    assert document.tax == expected
    assert document.amount == Decimal(expected_amount)
    assert not session.dirty
    document.post(session)
    records = session.scalars(
        select(Ledger).where(Ledger.transaction_id == document.id)
    ).all()
    before = [(row.id, row.amount, row.hash) for row in records]
    assert len(records) == 4
    assert sum(
        row.amount for row in records if row.post_account_id == control.id
    ) == Decimal(expected_tax)
    assert sum(row.amount for row in records if row.entry_type == Balance.BalanceType.DEBIT) == sum(
        row.amount for row in records if row.entry_type == Balance.BalanceType.CREDIT
    )
    for _ in range(2):
        assert document.tax == expected
    assert not session.dirty
    assert [(row.id, row.amount, row.hash) for row in records] == before
    assert document.is_secure(session)


def test_transaction_tax_aggregates_mixed_lines(tax_document, session):
    document, control = tax_document(
        CashSale,
        [
            ("44", "2.5", True, "GST", "10"),
            ("40", "2.5", False, "GST", "10"),
            ("18", "2", True, "OTHER", "12.5"),
            ("8", "0.5", False, "OTHER", "12.5"),
            ("200", "1", True, None, None),
        ],
    )
    expected = {
        "total": Decimal("24.5"),
        "taxes": {
            "GST": {"name": "GST", "rate": "10.00%", "amount": Decimal("20")},
            "OTHER": {"name": "OTHER", "rate": "12.50%", "amount": Decimal("4.5")},
        },
    }
    assert document.tax == expected
    assert document.amount == Decimal("460.5")
    document.post(session)
    assert document.tax == expected
    assert control.closing_balance(session) == Decimal("-24.5")


@pytest.mark.parametrize("lines", [[], [("100", "2.5", True, None, None)]])
def test_transaction_tax_without_taxes(tax_document, lines):
    document, _ = tax_document(CashSale, lines)
    # L3: the tax total with no taxes is Decimal(0), matching the
    # Decimal annotation on the amount property, not int 0.
    assert document.tax == {"total": Decimal(0), "taxes": {}}
    assert type(document.tax["total"]) is Decimal


def test_empty_transaction_amount_is_decimal_zero(tax_document):
    """L3: a transaction with no line items has a Decimal(0) amount,
    with the Decimal type, not int 0."""
    document, _ = tax_document(CashSale, [])
    assert document.amount == Decimal(0)
    assert type(document.amount) is Decimal


def test_transaction_tax_is_quantized_to_configured_scale(tax_document):
    """M6: the tax total is quantized to the configured scale (ROUND_HALF_UP).

    This replaces test_transaction_tax_retains_unrounded_precision, which
    pinned the bug: the unrounded 28-digit total
    Decimal("9.09090909090909090909090909") disagreed with the stored tax
    ledgers (Decimal("9.0909")) by up to half of 0.0001 per line. The
    summary now reports the same quantized value the ledgers store.
    """
    document, _ = tax_document(CashSale, [("100", "1", True, "GST", "10")])
    expected = Decimal("9.0909")
    assert document.tax["total"] == expected
    assert document.tax["taxes"]["GST"]["amount"] == expected


def test_transaction_tax_is_independent_of_caller_context(tax_document):
    """M6: the same tax computation returns the same result under any caller
    Decimal context, because it runs inside the explicit tax context.

    This replaces test_transaction_tax_preserves_exclusive_decimal_order,
    which pinned the dependence: under a caller localcontext of precision
    6 the same exclusive-tax computation returned Decimal("1.71163").
    The quantized result is now Decimal("1.7116") under precision 6 and
    under precision 28 alike (11.11 * 2.125 * 7.25 / 100 = 1.711634375,
    ROUND_HALF_UP to 4 places).
    """
    document, _ = tax_document(CashSale, [("11.11", "2.125", False, "TAX", "7.25")])
    for precision in (6, 28):
        with localcontext() as context:
            context.prec = precision
            assert document.tax["total"] == Decimal("1.7116")


def test_transaction_tax_with_flushed_integer_rate(session, tax_document):
    document, _ = tax_document(CashSale, [("110", "1", True, "TAX", "10")])
    tax = next(iter(document.line_items)).tax
    tax.rate = 10
    session.flush()
    assert type(tax.rate) is int
    assert document.tax["total"] == Decimal("10")
    assert isinstance(document.tax["total"], Decimal)
    assert not session.dirty
