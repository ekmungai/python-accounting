# tests/test_balance.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

from datetime import datetime
import pytest
from dateutil.relativedelta import relativedelta
from sqlalchemy import select
from python_accounting.models import (
    Balance,
    Currency,
    Entity,
    Transaction,
    Account,
)
from python_accounting.exceptions import (
    InvalidBalanceAccountError,
    InvalidBalanceTransactionError,
    NegativeValueError,
    InvalidBalanceDateError,
)


def test_balance_entity(session, entity, currency):
    """Tests the relationship between a balance and its associated entity"""
    account = Account(
        name="test account",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )

    session.add(account)
    session.flush()

    balance = Balance(
        transaction_date=datetime.now() - relativedelta(years=1),
        transaction_type=Transaction.TransactionType.CLIENT_INVOICE,
        amount=100,
        balance_type=Balance.BalanceType.DEBIT,
        account_id=account.id,
        entity_id=entity.id,
    )
    session.add(balance)
    session.commit()

    balance = session.get(Balance, balance.id)
    assert balance.transaction_no == f"{account.id}USD{datetime.today().year}"
    assert balance.entity.name == "Test Entity"


def test_balance_validation(session, entity, currency):
    """Tests the validation of balance objects"""

    account = Account(
        name="test account",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )

    session.add(account)
    session.flush()

    balance = Balance(
        transaction_date=datetime.now(),
        transaction_type=Transaction.TransactionType.CLIENT_INVOICE,
        amount=100,
        balance_type=Balance.BalanceType.DEBIT,
        account_id=account.id,
        entity_id=entity.id,
    )
    session.add(balance)
    with pytest.raises(InvalidBalanceDateError) as e:
        session.commit()
    assert (
        str(e.value)
        == (
            "Transaction date must be earlier than the first day of the Balance's"
            " Reporting Period."
        )
    )

    balance.transaction_date = datetime.now() - relativedelta(years=1)
    session.add(balance)

    account.account_type = Account.AccountType.OPERATING_REVENUE
    session.add(account)

    print(account.account_type)
    with pytest.raises(InvalidBalanceAccountError) as e:
        session.commit()
    assert str(e.value) == "Income Statement Accounts cannot have an opening balance."

    account.account_type = Account.AccountType.RECEIVABLE
    session.add(account)
    session.flush()

    balance.transaction_type = Transaction.TransactionType.CREDIT_NOTE
    session.add(balance)

    with pytest.raises(InvalidBalanceTransactionError) as e:
        session.commit()
    assert (
        str(e.value)
        == "Balance Transaction must be one of Client Invoice, Supplier Bill or Journal Entry."
    )

    balance.transaction_type = Transaction.TransactionType.JOURNAL_ENTRY
    balance.amount = -1
    session.add(balance)

    with pytest.raises(NegativeValueError) as e:
        session.commit()
    assert str(e.value) == "Balance amount cannot be negative."


def test_balance_isolation(session, entity, currency):
    """Tests the isolation of balance objects by entity"""

    account = Account(
        name="test account",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )

    session.add(account)
    session.flush()

    entity2 = Entity(name="Test Entity Two")
    session.add(entity2)
    session.flush()
    entity2 = session.get(Entity, entity2.id)

    # Write isolation: each Entity's record is added while the
    # session is bound to that Entity.
    session.add(
        Balance(
            transaction_date=datetime.now() - relativedelta(years=1),
            transaction_type=Transaction.TransactionType.CLIENT_INVOICE,
            amount=100,
            balance_type=Balance.BalanceType.DEBIT,
            account_id=account.id,
            entity_id=entity.id,
        ),
    )
    session.flush()
    session.entity = entity2
    currency2 = Currency(name="Euros", code="EUR", entity_id=entity2.id)
    session.add(currency2)
    session.flush()
    account2 = Account(
        name="test account two",
        account_type=Account.AccountType.BANK,
        currency_id=currency2.id,
        entity_id=entity2.id,
    )
    session.add(account2)
    session.flush()
    session.add(
        Balance(
            transaction_date=datetime.now() - relativedelta(years=1),
            transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
            amount=150,
            balance_type=Balance.BalanceType.DEBIT,
            account_id=account2.id,
            entity_id=entity2.id,
        ),
    )
    session.commit()
    session.entity = entity

    balances = session.scalars(select(Balance)).all()

    assert len(balances) == 1
    assert balances[0].transaction_type == Transaction.TransactionType.CLIENT_INVOICE
    assert balances[0].amount == 100
    assert balances[0].entity.name == "Test Entity"

    balance2 = session.get(Balance, 2)
    assert balance2 == None

    session.entity = entity2
    balances = session.scalars(select(Balance)).all()

    assert len(balances) == 1
    assert balances[0].transaction_type == Transaction.TransactionType.JOURNAL_ENTRY
    assert balances[0].amount == 150
    assert balances[0].entity.name == "Test Entity Two"

    balance1 = session.get(Balance, 1)
    assert balance1 == None


def test_balance_recycling(session, entity, currency):
    """Tests the deleting, restoring and destroying functions of the balance model"""

    account = Account(
        name="test account",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )

    session.add(account)
    session.flush()

    balance = Balance(
        transaction_date=datetime.now() - relativedelta(years=1),
        transaction_type=Transaction.TransactionType.CLIENT_INVOICE,
        amount=100,
        balance_type=Balance.BalanceType.DEBIT,
        account_id=account.id,
        entity_id=entity.id,
    )
    session.add(balance)
    session.flush()

    balance_id = balance.id

    session.delete(balance)

    balance = session.get(Balance, balance_id)
    assert balance == None

    balance = session.get(Balance, balance_id, include_deleted=True)
    assert balance != None
    session.restore(balance)

    balance = session.get(Balance, balance_id)
    assert balance != None

    session.destroy(balance)

    balance = session.get(Balance, balance_id)
    assert balance == None

    balance = session.get(Balance, balance_id, include_deleted=True)
    assert balance != None
    session.restore(balance)  # destroyed models canot be restored

    balance = session.get(Balance, balance_id)
    assert balance == None


def test_opening_trial_balance(session, entity, currency):
    """Tests the Chart of Accounts Opening Trial Balance"""
    account1 = Account(
        name="test account one",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    account2 = Account(
        name="test account two",
        account_type=Account.AccountType.PAYABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([account1, account2])
    session.flush()

    date = datetime.now() - relativedelta(years=1)
    session.add_all(
        [
            Balance(
                transaction_date=date,
                transaction_type=Transaction.TransactionType.CLIENT_INVOICE,
                amount=100,
                balance_type=Balance.BalanceType.DEBIT,
                account_id=account1.id,
                entity_id=entity.id,
            ),
            Balance(
                transaction_date=date,
                transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
                amount=25,
                balance_type=Balance.BalanceType.CREDIT,
                account_id=account1.id,
                entity_id=entity.id,
            ),
            Balance(
                transaction_date=date,
                transaction_type=Transaction.TransactionType.SUPPLIER_BILL,
                amount=50,
                balance_type=Balance.BalanceType.CREDIT,
                account_id=account2.id,
                entity_id=entity.id,
            ),
            Balance(
                transaction_date=date,
                transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
                amount=15,
                balance_type=Balance.BalanceType.DEBIT,
                account_id=account1.id,
                entity_id=entity.id,
            ),
            Balance(
                transaction_date=date,
                transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
                amount=40,
                balance_type=Balance.BalanceType.CREDIT,
                account_id=account2.id,
                entity_id=entity.id,
            ),
        ]
    )
    opening_trial_balance = Balance.opening_trial_balance(session)

    assert opening_trial_balance["debits"] == 90
    # L11: the credit total is returned as a positive total (90, not -90).
    assert opening_trial_balance["credits"] == 90
    assert opening_trial_balance["accounts"] == [account1, account2]


def _last_years_balance(session, freeze_today):
    """A Balance entered last year, seen after the Entity has moved on to this year."""

    year = datetime.now().year
    freeze_today(year - 1, 6, 15)
    entity = Entity(name="Test Entity")
    session.add(entity)
    session.commit()
    currency = Currency(name="US Dollars", code="USD", entity_id=entity.id)
    session.add(currency)
    session.flush()
    account = Account(
        name="Test Account",
        account_type=Account.AccountType.RECEIVABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(account)
    session.flush()
    balance = Balance(
        transaction_date=datetime(year - 2, 12, 1),
        transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
        amount=50,
        balance_type=Balance.BalanceType.DEBIT,
        account_id=account.id,
        entity_id=entity.id,
    )
    session.add(balance)
    session.commit()
    period_id = balance.reporting_period_id

    freeze_today(year, 6, 15)
    session.add(Entity(name="Test Entity Two"))
    session.commit()
    assert entity.reporting_period_id != period_id

    return balance, account, period_id


def test_balance_stays_in_its_period_when_edited(session, freeze_today):
    """Tests that saving a Balance does not move it to the current Reporting Period"""

    balance, account, period_id = _last_years_balance(session, freeze_today)
    year = datetime.now().year

    balance.reference = "Corrected"
    session.commit()

    assert balance.reporting_period_id == period_id
    assert account.opening_balance(session, year - 1) == 50
    assert account.opening_balance(session, year) == 0


def test_balance_stays_in_its_period_when_recycled(session, freeze_today):
    """Tests that deleting and restoring a Balance leaves its Reporting Period alone"""

    balance, _, period_id = _last_years_balance(session, freeze_today)

    session.delete(balance)
    session.commit()
    assert session.restore(balance)

    assert balance.reporting_period_id == period_id


def test_edited_balance_date_is_checked_against_its_own_period(session, freeze_today):
    """Tests that an edit cannot date a Balance within the period it opens"""

    balance, _, _ = _last_years_balance(session, freeze_today)

    balance.transaction_date = datetime(datetime.now().year - 1, 3, 1)
    with pytest.raises(InvalidBalanceDateError):
        session.commit()
