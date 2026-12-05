# tests/test_contribution_precedence.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Transaction.contribution() must subtract the credit side (H6).

The expression was written as ``debit or 0 - credit or 0``. Because
``-`` binds tighter than ``or``, that parsed as
``debit or (0 - credit) or 0``: whenever the debit sum was a nonzero
Decimal it was returned on its own and the credit sum was never
subtracted. The ported live probe (a 110 CashSale at 10 percent
inclusive) returned 10.0000 where the correct value is -100.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import select

from python_accounting.models import (
    Account,
    Balance,
    Ledger,
    LineItem,
    Tax,
)
from python_accounting.transactions import CashSale, JournalEntry


def _tax_inclusive_sale(session, entity, currency):
    """A 110 CashSale at 10 percent inclusive; returns (document, accounts)."""
    bank = Account(
        name="Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    sales = Account(
        name="Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    control = Account(
        name="Tax",
        account_type=Account.AccountType.CONTROL,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([bank, sales, control])
    session.flush()
    tax = Tax(
        name="TAX",
        code="TAX",
        rate=Decimal("10"),
        account_id=control.id,
        entity_id=entity.id,
    )
    session.add(tax)
    session.flush()
    document = CashSale(
        narration="Tax summary test",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=entity.id,
    )
    session.add(document)
    session.flush()
    line = LineItem(
        narration="Tax summary line",
        account_id=sales.id,
        amount=Decimal("44"),
        quantity=Decimal("2.5"),
        tax_inclusive=True,
        tax_id=tax.id,
        entity_id=entity.id,
    )
    session.add(line)
    session.flush()
    document.line_items.add(line)
    session.flush()
    document.post(session)
    return document, {"bank": bank, "sales": sales, "control": control}


def test_contribution_subtracts_credit_side(session, entity, currency):
    """Port of the live H6 probe: 110 CashSale at 10 percent inclusive."""
    document, accounts = _tax_inclusive_sale(session, entity, currency)
    sales = accounts["sales"]

    assert document.amount == Decimal("110.00000000")
    rows = session.scalars(
        select(Ledger)
        .where(Ledger.transaction_id == document.id)
        .where(Ledger.post_account_id == sales.id)
    ).all()
    debit = sum(
        (r.amount for r in rows if r.entry_type == Balance.BalanceType.DEBIT),
        Decimal("0"),
    )
    credit = sum(
        (r.amount for r in rows if r.entry_type == Balance.BalanceType.CREDIT),
        Decimal("0"),
    )
    # Hand-calculated from the probe: the sales account carries a debit
    # row of 10 (the tax split) and a credit row of 110 (the gross sale).
    assert debit == Decimal("10.0000")
    assert credit == Decimal("110.0000")

    assert document.contribution(session, sales) == Decimal("-100")
    assert sales.statement(session)["closing_balance"] == Decimal("-100")


def test_contribution_one_sided_account_unchanged(session, entity, currency):
    """An account posted on one side only keeps its existing value."""
    document, accounts = _tax_inclusive_sale(session, entity, currency)
    # The bank account carries only the debit of 110.
    assert document.contribution(session, accounts["bank"]) == Decimal("110")


def test_contribution_compound_journal_same_account_both_sides(
    session, entity, currency
):
    """A compound journal with the same account on both sides nets them."""
    main = Account(
        name="Main",
        account_type=Account.AccountType.INVENTORY,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    shared = Account(
        name="Shared",
        account_type=Account.AccountType.CONTRA_ASSET,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([main, shared])
    session.flush()

    transaction = JournalEntry(
        narration="Both sides test",
        transaction_date=datetime.now(),
        account_id=main.id,
        entity_id=entity.id,
        credited=False,
        main_account_amount=60,
        compound=True,
    )
    # L6: the compound balance check runs even with no line items, so
    # the entry cannot be committed before its line items exist. The
    # line items are persisted first and attached to the entry before
    # it is added to the session.
    credit_line = LineItem(
        narration="Credit line",
        account_id=shared.id,
        amount=100,
        credited=True,
        entity_id=entity.id,
    )
    debit_line = LineItem(
        narration="Debit line",
        account_id=shared.id,
        amount=40,
        entity_id=entity.id,
    )
    session.add_all([credit_line, debit_line])
    session.flush()
    transaction.line_items.update([credit_line, debit_line])
    session.add(transaction)
    session.commit()
    transaction.post(session)

    # Hand-calculated: shared carries a debit of 40 and a credit of 100,
    # so its contribution is 40 - 100 = -60; the main account supplies
    # the balancing debit of 60.
    assert transaction.contribution(session, shared) == Decimal("-60")
    assert transaction.contribution(session, main) == Decimal("60")
