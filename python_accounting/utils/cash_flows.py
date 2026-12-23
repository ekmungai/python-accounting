# utils/cash_flows.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Tells the cash flows of a period from the movements that involved no cash.

Every Ledger names both sides of its double entry, the Account it is posted to and the
folio Account, so the Ledgers show which Account types moved against each other. A pair
without a Bank Account is a movement without cash: equipment (Non Current Asset) against a
supplier (Payable), for example.

"""
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import case, func, select
from sqlalchemy.orm import aliased

from python_accounting.models import Account, Assignment, Balance, Ledger, Transaction
from python_accounting.utils.rounding import money_quantize


def _signed(session):
    """The total of Ledgers, debits positive, in the currency the reports use."""
    amount = (
        Ledger.local_amount if session.entity.currency_id is not None else Ledger.amount
    )
    debit = Balance.BalanceType.DEBIT
    return func.sum(case((Ledger.entry_type == debit, amount), else_=-amount))


def _sides(post, folio) -> tuple:
    return (
        post.c.account_type,
        post.c.statement_category,
        folio.c.account_type,
        folio.c.statement_category,
    )


def _in_period(query, session, start_date, end_date):
    return (
        query.where(Ledger.entity_id == session.entity.id)
        .where(Ledger.transaction_date >= start_date)
        .where(Ledger.transaction_date <= end_date)
    )


def _totals(rows, group) -> dict:
    """Adds up rows of the type and category of the two sides, by their groups."""
    totals = defaultdict(int)
    for *sides, amount in rows:
        first, first_category, second, second_category = (
            side.name if side is not None else None for side in sides
        )
        totals[
            group(first, first_category), group(second, second_category)
        ] += amount
    return totals


def pairs(session, start_date, end_date, group) -> dict:
    """
    What groups of Accounts moved against each other in the period.

    Args:
        session (Session): The accounting session.
        start_date (datetime): The earliest transaction date to include.
        end_date (datetime): The latest transaction date to include.
        group (function): Gives the group of an Account, a string, from the names of its
            type and its statement category (None if it has none).

    Returns:
        dict: The amount debited (negative if credited) to the first group with the second
        on the other side, by the two groups. Each pair is there once.
    """
    # The tables rather than the models, whose recyclable rows are not needed here.
    post, folio = Account.__table__.alias(), Account.__table__.alias()
    rows = session.execute(
        _in_period(
            select(*_sides(post, folio), _signed(session))
            .select_from(Ledger)
            .join(post, post.c.id == Ledger.post_account_id)
            .join(folio, folio.c.id == Ledger.folio_account_id)
            .group_by(*_sides(post, folio)),
            session,
            start_date,
            end_date,
        )
    )
    # The other direction has the same amount with the opposite sign.
    return {
        (first, second): amount
        for (first, second), amount in _totals(rows, group).items()
        if first <= second and amount
    }


def movements_outside_equity(session, start_date, end_date) -> dict:
    """
    What Equity Accounts moved against Accounts of other types in the period.

    Args:
        session (Session): The accounting session.
        start_date (datetime): The earliest transaction date to include.
        end_date (datetime): The latest transaction date to include.

    Returns:
        dict: The amount debited (negative if credited), by Account id.
    """
    post, folio = Account.__table__.alias(), Account.__table__.alias()
    equity = Account.AccountType.EQUITY
    return dict(
        session.execute(
            _in_period(
                select(Ledger.post_account_id, _signed(session))
                .join(post, post.c.id == Ledger.post_account_id)
                .join(folio, folio.c.id == Ledger.folio_account_id)
                .where(post.c.account_type == equity)
                .where(folio.c.account_type != equity)
                .group_by(Ledger.post_account_id),
                session,
                start_date,
                end_date,
            )
        ).all()
    )


def exchange_on_cash(session, start_date, end_date) -> Decimal:
    """
    The exchange differences posted to Bank Accounts in the period, a gain positive.

    Args:
        session (Session): The accounting session.
        start_date (datetime): The earliest transaction date to include.
        end_date (datetime): The latest transaction date to include.

    Returns:
        Decimal: What the Entity's exchange differences Account moved the Bank Accounts by.
    """
    differences_account_id = session.entity.exchange_differences_account_id
    if differences_account_id is None:
        return 0
    post = Account.__table__.alias()
    return (
        session.scalar(
            _in_period(
                select(_signed(session))
                .select_from(Ledger)
                .join(post, post.c.id == Ledger.post_account_id)
                .where(post.c.account_type == Account.AccountType.BANK)
                .where(Ledger.folio_account_id == differences_account_id),
                session,
                start_date,
                end_date,
            )
        )
        or 0
    )


def _lines(session, transaction_ids, group) -> dict:
    """
    What was debited to each Account of the Transactions, by the groups of the two sides.
    In the Transactions' own currencies, as Assignments are.
    """
    post, folio = Account.__table__.alias(), Account.__table__.alias()
    debit = Balance.BalanceType.DEBIT
    rows = defaultdict(list)
    for transaction_id, account_id, *row in session.execute(
        select(
            Ledger.transaction_id,
            Ledger.post_account_id,
            *_sides(post, folio),
            func.sum(
                case((Ledger.entry_type == debit, Ledger.amount), else_=-Ledger.amount)
            ),
        )
        .join(post, post.c.id == Ledger.post_account_id)
        .join(folio, folio.c.id == Ledger.folio_account_id)
        .where(Ledger.entity_id == session.entity.id)
        .where(Ledger.transaction_id.in_(transaction_ids))
        .group_by(
            Ledger.transaction_id, Ledger.post_account_id, *_sides(post, folio)
        )
    ):
        rows[transaction_id, account_id].append(row)
    return {key: _totals(value, group) for key, value in rows.items()}


def settled_pairs(  # pylint: disable=too-many-locals
    session, start_date, end_date, group
) -> dict:
    """
    What the payments and receipts of the period settled, by what was bought or sold.

    A Supplier Payment assigned to a bill for equipment paid for equipment, not for goods
    or services. An Assignment that settles part of a Transaction settles the same part of
    each of its lines.

    Args:
        session (Session): The accounting session.
        start_date (datetime): The earliest transaction date of the payments and receipts.
        end_date (datetime): The latest transaction date, and Assignment date.
        group (function): Gives the group of an Account, as for `pairs`.

    Returns:
        dict: The amount, by the group of the supplier or client and the one on the other
        side of the Transaction that was settled. A payment is negative.
    """
    kinds = Transaction.TransactionType
    settling = aliased(Transaction, flat=True)
    assignments = session.execute(
        select(
            Assignment.assigned_id,
            Assignment.amount,
            settling.account_id,
            settling.exchange_rate,
        )
        .join(settling, settling.id == Assignment.transaction_id)
        .where(Assignment.entity_id == session.entity.id)
        .where(Assignment.assigned_type != Balance.__name__)
        .where(Assignment.assignment_date <= end_date)
        .where(settling.transaction_date >= start_date)
        .where(settling.transaction_date <= end_date)
        .where(
            settling.transaction_type.in_((kinds.SUPPLIER_PAYMENT, kinds.CLIENT_RECEIPT))
        )
    ).all()
    if not assignments:
        return {}

    lines = _lines(session, {assigned_id for assigned_id, *_ in assignments}, group)
    local = session.entity.currency_id is not None
    settled = defaultdict(Decimal)
    for assigned_id, amount, account_id, rate in assignments:
        shares = lines.get((assigned_id, account_id), {})
        total = sum(shares.values())
        if not total:
            continue
        if local:
            amount *= rate or 1
        for pair, share in shares.items():
            settled[pair] += money_quantize(amount * share / abs(total))
    return settled
