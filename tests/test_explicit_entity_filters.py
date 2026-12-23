# tests/test_explicit_entity_filters.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Regression tests for explicit entity filters (L5).

Before this fix Account.section_balances, Balance.opening_trial_balance,
AssigningMixin.assignments and ClearingMixin.clearances had no explicit
entity filter and relied only on the global loader criteria, which is
skipped for column and relationship loads and whenever ignore_isolation
is set. With ignore_isolation on, the first two leaked the other
entity's accounts; the last two returned any Assignment row whose ids
matched, whatever entity it belonged to.
"""
from datetime import datetime

from dateutil.relativedelta import relativedelta
from sqlalchemy import update

from python_accounting.models import (
    Account,
    Assignment,
    Balance,
    Currency,
    Entity,
    Transaction,
)
from python_accounting.transactions import ClientInvoice, ClientReceipt


def _bank_balance(session, entity, currency, amount):
    account = Account(
        name="Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(account)
    session.flush()
    session.add(
        Balance(
            transaction_date=datetime.now() - relativedelta(years=1),
            transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
            amount=amount,
            balance_type=Balance.BalanceType.DEBIT,
            account_id=account.id,
            entity_id=entity.id,
        )
    )
    session.flush()
    return account


def test_section_balances_and_trial_balance_stay_scoped(
    session, entity, currency
):
    """L5: with ignore_isolation on, section balances and the opening
    trial balance still report only the session entity's accounts."""
    _bank_balance(session, entity, currency, 100)

    session.entity = None
    other = Entity(name="Test Entity Two")
    session.add(other)
    session.flush()
    other_currency = Currency(
        name="Euros", code="EUR", entity_id=other.id
    )
    session.add(other_currency)
    session.flush()
    _bank_balance(session, other, other_currency, 500)
    session.commit()
    session.entity = entity

    try:
        session.info["ignore_isolation"] = True
        balances = Account.section_balances(
            session, [Account.AccountType.BANK]
        )
        assert balances["closing"] == 100
        assert balances["opening"] == 100
        accounts = [
            account
            for category in balances["categories"].values()
            for account in category["accounts"]
        ]
        assert [account.entity_id for account in accounts] == [entity.id]

        trial = Balance.opening_trial_balance(session)
        assert trial["debits"] == 100
        assert trial["credits"] == 0
        assert [account.entity_id for account in trial["accounts"]] == [
            entity.id
        ]
    finally:
        session.info["ignore_isolation"] = False


def test_assignments_and_clearances_stay_scoped(
    session, entity, currency, post_document
):
    """L5: with ignore_isolation on, assignments() and clearances() still
    exclude an Assignment row that belongs to another entity, even when
    its transaction and assigned ids match this entity's documents."""
    year = datetime.now().year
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
    invoice = post_document(
        ClientInvoice, account, revenue, datetime(year, 1, 2), "100"
    )
    receipt = post_document(
        ClientReceipt, account, bank, datetime(year, 1, 10), "50"
    )
    assignment = Assignment(
        assignment_date=datetime(year, 1, 10),
        transaction_id=receipt.id,
        assigned_id=invoice.id,
        assigned_type=ClientInvoice.__name__,
        entity_id=entity.id,
        amount=50,
    )
    session.add(assignment)
    session.flush()

    # The same rows under the default session, before any isolation is
    # switched off: the explicit filter changes nothing there.
    assert [a.id for a in receipt.assignments(session)] == [assignment.id]
    assert [a.id for a in invoice.clearances(session)] == [assignment.id]

    other = Entity(name="Test Entity Two")
    session.add(other)
    session.flush()
    # Corrupt the row's entity by hand (a bulk/Core write bypassing
    # validation): it now belongs to the other entity while its
    # transaction and assigned ids still point at this entity's documents.
    session.connection().execute(
        update(Assignment.__table__)
        .where(Assignment.__table__.c.id == assignment.id)
        .values(entity_id=other.id)
    )
    session.commit()

    try:
        session.info["ignore_isolation"] = True
        assert not receipt.assignments(session)
        assert not invoice.clearances(session)
    finally:
        session.info["ignore_isolation"] = False
