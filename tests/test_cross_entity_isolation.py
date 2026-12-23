# tests/test_cross_entity_isolation.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Cross-entity isolation tests (M16).

The suite already proves isolation for users
(`tests/test_entity.py::test_entity_isolation`); these tests prove the
same boundary for the accounting data itself: ledgers, balances,
account statements, and reports. Each test builds two entities with
different, hand-calculated figures (100 in the first, 250 in the
second) so that a leak is visible as a wrong total, not just as an
extra row.

`ignore_isolation` stays off by default for report queries: the
reports in these tests run under the default session and still see
only their own entity, and the last test asserts the flag itself.
"""

from datetime import datetime

from dateutil.relativedelta import relativedelta
from sqlalchemy import select

from python_accounting.config import config
from python_accounting.models import (
    Account,
    Balance,
    Currency,
    Entity,
    Ledger,
    Transaction,
)
from python_accounting.reports import BalanceSheet, IncomeStatement, TrialBalance
from python_accounting.transactions import CashSale


def _second_entity(session):
    """Create a second entity and switch the session to it.

    Mirrors `test_entity_isolation`: the session entity must be cleared
    first, otherwise the new entity is never adopted.
    """
    session.entity = None
    entity2 = Entity(name="Test Entity Two")
    session.add(entity2)
    session.flush()
    entity2 = session.get(Entity, entity2.id)
    assert session.entity.id == entity2.id
    return entity2


def _sale_accounts(session, entity_id, currency_id):
    """A bank and a revenue account for one CashSale."""
    bank = Account(
        name="Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency_id,
        entity_id=entity_id,
    )
    revenue = Account(
        name="Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency_id,
        entity_id=entity_id,
    )
    session.add_all([bank, revenue])
    session.flush()
    return bank, revenue


def _two_entities_with_sales(session, entity, currency, post_document):
    """Two entities, each with one posted CashSale: 100 and 250.

    Returns (entity2, bank1, bank2, entity1_ledger_ids,
    entity2_ledger_ids). On return the session is on the second entity.
    """
    bank1, revenue1 = _sale_accounts(session, entity.id, currency.id)
    post_document(CashSale, bank1, revenue1, datetime.now(), "100")
    ledger_ids_1 = [ledger.id for ledger in session.scalars(select(Ledger)).all()]

    entity2 = _second_entity(session)
    currency2 = Currency(name="US Dollars", code="USD", entity_id=entity2.id)
    session.add(currency2)
    session.flush()
    bank2, revenue2 = _sale_accounts(session, entity2.id, currency2.id)
    post_document(CashSale, bank2, revenue2, datetime.now(), "250")
    ledger_ids_2 = [ledger.id for ledger in session.scalars(select(Ledger)).all()]
    return entity2, bank1, bank2, ledger_ids_1, ledger_ids_2


def test_cross_entity_ledgers_invisible(
    session, entity, currency, post_document
):
    """M16: one entity's ledgers are invisible to the other entity.

    A 100 CashSale posts two ledgers (bank debit, revenue credit) and
    a 250 CashSale posts two more. Each session entity sees only its
    own two, and `session.get` on the other entity's ledger id returns
    None, exactly as the user isolation test asserts for users.
    """
    entity2, _, _, ledger_ids_1, ledger_ids_2 = _two_entities_with_sales(
        session, entity, currency, post_document
    )

    # On the second entity: only its own two ledgers.
    ledgers_2 = session.scalars(select(Ledger)).all()
    assert len(ledgers_2) == 2
    assert {ledger.entity_id for ledger in ledgers_2} == {entity2.id}
    assert session.get(Ledger, ledger_ids_1[0]) is None

    # Back on the first entity: only its own two ledgers.
    session.entity = entity
    ledgers_1 = session.scalars(select(Ledger)).all()
    assert len(ledgers_1) == 2
    assert {ledger.entity_id for ledger in ledgers_1} == {entity.id}
    assert session.get(Ledger, ledger_ids_2[0]) is None


def test_cross_entity_balances_invisible(session, entity, currency):
    """M16: one entity's opening balances are invisible to the other.

    A 100 debit balance sits on the first entity's inventory account
    and a 100 credit balance on the second entity's liability account.
    Each entity's opening trial balance lists only its own account,
    and a direct Balance query returns only its own row.
    """
    inventory = Account(
        name="Inventory",
        account_type=Account.AccountType.INVENTORY,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(inventory)
    session.flush()
    session.add(
        Balance(
            transaction_date=datetime.now() - relativedelta(years=1),
            transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
            amount=100,
            balance_type=Balance.BalanceType.DEBIT,
            account_id=inventory.id,
            entity_id=entity.id,
        )
    )
    session.commit()

    entity2 = _second_entity(session)
    currency2 = Currency(name="US Dollars", code="USD", entity_id=entity2.id)
    session.add(currency2)
    session.flush()
    liability = Account(
        name="Liability",
        account_type=Account.AccountType.CURRENT_LIABILITY,
        currency_id=currency2.id,
        entity_id=entity2.id,
    )
    session.add(liability)
    session.flush()
    session.add(
        Balance(
            transaction_date=datetime.now() - relativedelta(years=1),
            transaction_type=Transaction.TransactionType.SUPPLIER_BILL,
            amount=100,
            balance_type=Balance.BalanceType.CREDIT,
            account_id=liability.id,
            entity_id=entity2.id,
        )
    )
    session.commit()

    # Second entity: only its own credit balance.
    balances_2 = session.scalars(select(Balance)).all()
    assert len(balances_2) == 1
    assert balances_2[0].entity_id == entity2.id
    opening_2 = Balance.opening_trial_balance(session)
    assert opening_2["debits"] == 0
    # L11: the credit total is returned as a positive total.
    assert opening_2["credits"] == 100
    assert opening_2["accounts"] == [liability]

    # First entity: only its own debit balance.
    session.entity = entity
    balances_1 = session.scalars(select(Balance)).all()
    assert len(balances_1) == 1
    assert balances_1[0].entity_id == entity.id
    opening_1 = Balance.opening_trial_balance(session)
    assert opening_1["debits"] == 100
    assert opening_1["credits"] == 0
    assert opening_1["accounts"] == [inventory]


def test_cross_entity_statements_invisible(
    session, entity, currency, post_document
):
    """M16: an account statement shows only its own entity's postings.

    The first entity's bank closes at 100 on one transaction and the
    second's at 250. Viewed from the other entity, the same account
    object shows no transactions and a closing balance equal to its
    (zero) opening balance.
    """
    entity2, bank1, bank2, _, _ = _two_entities_with_sales(
        session, entity, currency, post_document
    )

    statement_2 = bank2.statement(session)
    assert statement_2["closing_balance"] == 250
    assert len(statement_2["transactions"]) == 1

    session.entity = entity
    statement_1 = bank1.statement(session)
    assert statement_1["closing_balance"] == 100
    assert len(statement_1["transactions"]) == 1

    # The first entity's bank, viewed from the second entity: nothing.
    session.entity = entity2
    statement_1_elsewhere = bank1.statement(session)
    assert not statement_1_elsewhere["transactions"]
    assert (
        statement_1_elsewhere["closing_balance"]
        == statement_1_elsewhere["opening_balance"]
        == 0
    )


def test_cross_entity_reports_invisible(
    session, entity, currency, post_document
):
    """M16: reports total only their own entity's postings.

    A 100 sale in the first entity and a 250 sale in the second: the
    trial balance debits and credits read 100 under the first entity
    and 250 under the second, never the combined 350; the balance
    sheet and income statement agree per entity.
    """
    _two_entities_with_sales(session, entity, currency, post_document)

    trial_2 = TrialBalance(session)
    assert trial_2.result_amounts["DEBIT"] == 250
    assert trial_2.result_amounts["CREDIT"] == 250
    balance_2 = BalanceSheet(session)
    assert balance_2.totals["ASSETS"] == 250
    income_2 = IncomeStatement(session)
    assert income_2.totals["OPERATING_REVENUES"] == -250

    session.entity = entity
    trial_1 = TrialBalance(session)
    assert trial_1.result_amounts["DEBIT"] == 100
    assert trial_1.result_amounts["CREDIT"] == 100
    balance_1 = BalanceSheet(session)
    assert balance_1.totals["ASSETS"] == 100
    income_1 = IncomeStatement(session)
    assert income_1.totals["OPERATING_REVENUES"] == -100


def test_ignore_isolation_off_by_default_for_report_queries(
    session, entity, currency, post_document
):
    """M16: `ignore_isolation` stays off by default for report queries.

    The configured default and the session default are both False, and
    a trial balance built under that default still totals only its
    own entity's 100 sale, not the combined 350.
    """
    assert config.database["ignore_isolation"] is False
    assert session.info["ignore_isolation"] is False

    _two_entities_with_sales(session, entity, currency, post_document)
    session.entity = entity
    trial_1 = TrialBalance(session)
    assert trial_1.result_amounts["DEBIT"] == 100
    assert trial_1.result_amounts["CREDIT"] == 100


def test_isolation_depends_on_the_default_flag(
    session, entity, currency, post_document
):
    """M16 (control): with `ignore_isolation` switched on, the same
    ledger query leaks across entities, so the isolation the other
    tests assert comes from the default-off flag, not from the data.
    """
    _two_entities_with_sales(session, entity, currency, post_document)
    session.entity = entity
    assert len(session.scalars(select(Ledger)).all()) == 2
    session.info["ignore_isolation"] = True
    assert len(session.scalars(select(Ledger)).all()) == 4
