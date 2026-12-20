# tests/test_rounding_policy.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Regression and property tests for the explicit rounding policy (M6).

One mode, ROUND_HALF_UP (MONEY_ROUNDING); every money result is quantized
to the configured scale at computation; a split total is allocated back
across its lines by the largest-remainder rule, so the lines sum exactly
to the quantized total and the summaries agree with the stored ledgers.
All expected values below are hand-calculated, never pasted from the code.
"""
from decimal import Decimal, ROUND_HALF_UP, localcontext

from hypothesis import given, settings, strategies as st

from python_accounting.transactions import CashSale
from python_accounting.utils.rounding import (
    MONEY_ROUNDING,
    TAX_PRECISION,
    allocate_largest_remainder,
    line_tax_amounts,
    money_quantize,
)

def test_money_rounding_is_half_up():
    """The one rounding mode is ROUND_HALF_UP, not the Decimal default."""
    assert MONEY_ROUNDING is ROUND_HALF_UP
    # 1.00005 rounds up to 1.0001 under HALF_UP; HALF_EVEN would give 1.0000.
    assert money_quantize(Decimal("1.00005")) == Decimal("1.0001")
    assert money_quantize(Decimal("1.00004")) == Decimal("1.0000")


def test_tax_total_and_ledgers_agree(tax_document, session):
    """M6: the 100 at 10% inclusive summary equals the stored tax ledgers.

    Before this fix Transaction.tax reported the unrounded 28-digit
    Decimal("9.09090909090909090909090909") while the ledgers stored
    Decimal("9.0909").
    """
    document, control = tax_document(CashSale, [("100", "1", True, "GST", "10")])
    assert document.tax["total"] == Decimal("9.0909")
    assert document.amount == Decimal("100")
    document.post(session)
    # Explicit commit: posting no longer commits the session.
    session.commit()
    stored_tax = sum(
        row.amount for row in document.ledgers if row.post_account_id == control.id
    )
    assert stored_tax == document.tax["total"]
    assert control.closing_balance(session) == Decimal("-9.0909")


def test_largest_remainder_goes_to_largest_line(tax_document, session):
    """M6: two 33.335 lines at 10% inclusive split a 6.0609 total.

    Each raw line tax is 33.335 - 33.335 / 1.1 = 3.0304545..., which
    quantizes to 3.0305; two of those sum to 6.0610, but the quantized
    total of the raw sum (6.0609090...) is 6.0609. The -0.0001 remainder
    goes to (one of) the largest lines, so the lines are 3.0304 and
    3.0305 and sum exactly to the total.
    """
    document, control = tax_document(
        CashSale,
        [("33.335", "1", True, "GST", "10"), ("33.335", "1", True, "GST", "10")],
    )
    assert document.tax["total"] == Decimal("6.0609")
    assert document.tax["taxes"]["GST"]["amount"] == Decimal("6.0609")
    document.post(session)
    # Explicit commit: posting no longer commits the session.
    session.commit()
    stored = sorted(
        row.amount for row in document.ledgers if row.post_account_id == control.id
    )
    assert stored == [Decimal("3.0304"), Decimal("3.0305")]
    assert sum(stored) == document.tax["total"]


def test_allocate_largest_remainder_splits_exactly():
    """The helper behind the split: 1.00005 + 1.00005 totals 2.0001, not 2.0002."""
    assert allocate_largest_remainder(
        Decimal("2.0001"), [Decimal("1.00005"), Decimal("1.00005")]
    ) == [Decimal("1.0000"), Decimal("1.0001")]


def test_line_tax_amounts_match_posted_ledgers(tax_document, session):
    """M6: summaries equal stored ledger sums on a mixed multi-line document."""
    document, control = tax_document(
        CashSale,
        [
            ("44", "2.5", True, "GST", "10"),
            ("40", "2.5", False, "GST", "10"),
            ("18", "2", True, "OTHER", "12.5"),
        ],
    )
    assert document.tax["total"] == Decimal("24")
    assert document.amount == Decimal("256")
    document.post(session)
    # Explicit commit: posting no longer commits the session.
    session.commit()
    stored_tax = sum(
        row.amount for row in document.ledgers if row.post_account_id == control.id
    )
    assert stored_tax == document.tax["total"]


# --- Property tests (Hypothesis, dev-only) ---------------------------------

raw_amounts = st.lists(
    st.decimals(
        min_value=Decimal("0"), max_value=Decimal("10000"), places=5
    ),
    min_size=1,
    max_size=5,
)


@settings(max_examples=100)
@given(raw_amounts)
def test_allocated_lines_sum_to_quantized_total(amounts):
    """Quantized lines sum exactly to the quantized total, never gaining
    or losing a cent in the last place."""
    total = money_quantize(sum(amounts, Decimal(0)))
    allocated = allocate_largest_remainder(total, amounts)
    assert sum(allocated, Decimal(0)) == total
    assert len(allocated) == len(amounts)
    for raw, line in zip(amounts, allocated):
        # Each line is its quantized raw value, except the one line that
        # takes the remainder, which moves by at most 0.0005 either way.
        assert abs(line - money_quantize(raw)) <= Decimal("0.0005")


@settings(max_examples=100)
@given(raw_amounts)
def test_remainder_goes_to_a_largest_line(amounts):
    """The only line that may differ from its quantized raw value is a
    largest line."""
    total = money_quantize(sum(amounts, Decimal(0)))
    quantized = [money_quantize(amount) for amount in amounts]
    allocated = allocate_largest_remainder(total, amounts)
    changed = [
        index
        for index, (before, after) in enumerate(zip(quantized, allocated))
        if before != after
    ]
    assert len(changed) <= 1
    if changed:
        assert quantized[changed[0]] == max(quantized)


tax_lines = st.lists(
    st.tuples(
        st.decimals(min_value=Decimal("0"), max_value=Decimal("10000"), places=5),
        st.decimals(min_value=Decimal("1"), max_value=Decimal("3"), places=3),
        st.decimals(min_value=Decimal("0"), max_value=Decimal("25"), places=2),
        st.booleans(),
    ),
    min_size=1,
    max_size=4,
)


@settings(max_examples=100)
@given(tax_lines)
def test_line_tax_amounts_sum_to_total(lines):
    """Per-line tax amounts always sum exactly to the reported tax total."""
    total, amounts = line_tax_amounts(lines)
    assert sum(amounts, Decimal(0)) == total
    assert total == money_quantize(total)
    for amount in amounts:
        assert amount == money_quantize(amount)


@settings(max_examples=100)
@given(tax_lines)
def test_line_tax_amounts_ignore_caller_context(lines):
    """The same lines give the same tax under a precision-6 caller context
    as under the default context."""
    with localcontext() as context:
        context.prec = 6
        narrow = line_tax_amounts(lines)
    with localcontext() as context:
        context.prec = TAX_PRECISION
        named = line_tax_amounts(lines)
    assert narrow == named


def test_remainder_never_goes_to_an_untaxed_line():
    """When every taxed line rounds to zero, the remainder still goes to a
    taxed line: an untaxed line has no tax ledger to post it to."""
    total, amounts = line_tax_amounts(
        [
            (Decimal("100"), Decimal("1"), None, False),
            (Decimal("0.0004"), Decimal("1"), Decimal("10"), False),
            (Decimal("0.0004"), Decimal("1"), Decimal("10"), False),
        ]
    )
    assert total == Decimal("0.0001")
    assert amounts == [Decimal("0"), Decimal("0.0001"), Decimal("0")]
