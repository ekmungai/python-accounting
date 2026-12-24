# utils/rounding.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Explicit money rounding.

One rounding mode for all money in the library: ROUND_HALF_UP, stated once
as MONEY_ROUNDING. Every money result is quantized at the point it is
computed, not at storage, so the Python-side summaries agree with the stored
ledgers. It is quantized to the `decimal_places` of its Currency, or to
MONEY_SCALE, the scale of the amount columns, where the Currency has none set.
Tax computations run inside an explicit localcontext with TAX_PRECISION, so
a result never depends on the caller's ambient Decimal context.
"""

from decimal import Decimal, ROUND_HALF_UP, localcontext

MONEY_ROUNDING = ROUND_HALF_UP
"""(str): The one rounding mode for money. No other mode is used for money."""

MONEY_SCALE = 4
"""(int): The decimal places money is quantized to, those of the amount columns."""

TAX_PRECISION = 28
"""(int): Precision of the explicit Decimal context tax computations run in.

28 matches the default Decimal context precision, so naming the context
changes nothing about the arithmetic itself; it only makes the result
independent of whatever context the caller happens to be using.
"""


_ISO_4217_PLACES = {
    0: (
        "BIF CLP DJF GNF ISK JPY KMF KRW PYG RWF UGX UYI VND VUV XAF XOF XPF"
    ).split(),
    3: "BHD IQD JOD KWD LYD OMR TND".split(),
}


def iso_decimal_places(code: str) -> int:
    """
    The decimal places of a currency's smallest unit in ISO 4217, e.g. 2 for EUR, 0 for JPY.

    Args:
        code (str): The ISO 4217 code. A code that is not known gets 2, as most have.

    Returns:
        int: The decimal places, to set as a Currency's `decimal_places`.
    """
    return next(
        (
            places
            for places, codes in _ISO_4217_PLACES.items()
            if code.upper() in codes
        ),
        2,
    )


def money_quantize(value: Decimal, places: int = None) -> Decimal:
    """
    Quantize a money value with MONEY_ROUNDING.

    Args:
        value (Decimal): The money value to quantize.
        places (`int`, optional): The decimal places, a Currency's `decimal_places`.
            Defaults to MONEY_SCALE.

    Returns:
        Decimal: The rounded value.
    """
    places = MONEY_SCALE if places is None else places
    with localcontext() as context:
        context.prec = TAX_PRECISION
        return Decimal(value).quantize(
            Decimal(1).scaleb(-places), rounding=MONEY_ROUNDING
        )


def allocate_largest_remainder(
    total: Decimal, raw_amounts: list, eligible: list = None, places: int = None
) -> list:
    """
    Split a quantized total into lines by the largest-remainder rule.

    Each raw amount is quantized with MONEY_ROUNDING, and the rounding
    remainder (total minus the sum of the quantized lines, at most half a
    unit in the last place per line either way) goes to the largest
    eligible line, so the lines sum exactly to the total. Ties go to the
    first largest line.

    Args:
        total (Decimal): The quantized total the lines must sum to.
        raw_amounts (list): The unrounded amounts to split.
        eligible (list, optional): Whether each line may take the
            remainder. Defaults to every line.
        places (`int`, optional): The decimal places of the lines. Defaults to
            MONEY_SCALE.

    Returns:
        list: The quantized amounts, one per raw amount, summing to total.
    """
    with localcontext() as context:
        context.prec = TAX_PRECISION
        quantized = [money_quantize(amount, places) for amount in raw_amounts]
        if eligible is None:
            eligible = [True] * len(quantized)
        candidates = [i for i in range(len(quantized)) if eligible[i]]
        if not candidates:
            return quantized
        remainder = total - sum(quantized, Decimal(0))
        if remainder:
            largest = max(candidates, key=lambda i: quantized[i])
            quantized[largest] += remainder
        return quantized


def raw_tax_amount(amount: Decimal, quantity: Decimal, rate, inclusive: bool) -> Decimal:
    """
    The unrounded tax on one line item, inside the explicit tax context.

    Args:
        amount (Decimal): The line item amount.
        quantity (Decimal): The line item quantity.
        rate: The tax rate (int or Decimal).
        inclusive (bool): Whether the tax is included in the amount.

    Returns:
        Decimal: The unrounded tax amount.
    """
    with localcontext() as context:
        context.prec = TAX_PRECISION
        gross = Decimal(amount) * Decimal(quantity)
        if inclusive:
            return gross - (gross / (1 + Decimal(rate) / Decimal("100")))
        return Decimal(rate) * gross / 100


def line_tax_amounts_for_items(line_items: list, places: int = None) -> tuple:
    """
    The quantized tax total and per-line tax amounts for LineItem objects.

    Builds the (amount, quantity, rate, inclusive) tuples from the line
    items and passes them to line_tax_amounts, so the tax ledgers posted
    by Ledger._post_simple and the summary in Transaction._line_tax_amounts
    are computed from the same inputs.

    Args:
        line_items (list): The LineItem objects.
        places (`int`, optional): The decimal places to round to. When given, the tax is
            on each line's amount rounded to them, which is what the line posts.

    Returns:
        tuple: (total_tax, [tax amount per line, aligned with line_items]).
    """
    return line_tax_amounts(
        [
            (
                (
                    line_item.amount
                    if places is None
                    else money_quantize(line_item.amount * line_item.quantity, places)
                ),
                line_item.quantity if places is None else Decimal(1),
                line_item.tax.rate if line_item.tax_id else None,
                line_item.tax_inclusive,
            )
            for line_item in line_items
        ],
        places,
    )


def line_tax_amounts(lines: list, places: int = None) -> tuple:
    """
    The quantized tax total and per-line tax amounts for line items.

    Each line is (amount, quantity, rate, inclusive); lines with a rate of
    None carry no tax and get Decimal(0). The total is the quantized sum of
    the raw per-line taxes, split back across the taxed lines by the
    largest-remainder rule, so the per-line amounts sum exactly to the
    total and no tax is put on a line that has none. Tax on every line is
    computed inside the explicit tax context,
    so the result is the same whatever Decimal context the caller uses.

    Args:
        lines (list): The line items as (amount, quantity, rate, inclusive).
        places (`int`, optional): The decimal places to round to. Defaults to MONEY_SCALE.

    Returns:
        tuple: (total_tax, [tax amount per line, aligned with lines]).
    """
    with localcontext() as context:
        context.prec = TAX_PRECISION
        raw_amounts = [
            (
                raw_tax_amount(amount, quantity, rate, inclusive)
                if rate is not None
                else Decimal(0)
            )
            for amount, quantity, rate, inclusive in lines
        ]
        total = money_quantize(sum(raw_amounts, Decimal(0)), places)
        taxed = [rate is not None for _, _, rate, _ in lines]
        return total, allocate_largest_remainder(total, raw_amounts, taxed, places)
