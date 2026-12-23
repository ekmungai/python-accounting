# tests/test_schedule_balance_dates.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Regression tests for schedule Balance dates (M8).

Before this fix the schedule took every Balance of the Reporting Period
containing the end date, whatever its date, so a mid-year Balance dated
after the end date was included with a negative age. Balances still
belong to the Reporting Period they were entered in: each period's
opening is its own Balances.
"""
from datetime import datetime

from python_accounting.models import Account, Balance, ReportingPeriod, Transaction
from python_accounting.reports import BalanceSheet


def _receivable_account(session, entity, currency):
    account = Account(
        name="Receivables",
        account_type=Account.AccountType.RECEIVABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(account)
    session.flush()
    return account


def _balance(session, entity, account, date, amount):
    balance = Balance(
        transaction_date=date,
        transaction_type=Transaction.TransactionType.CLIENT_INVOICE,
        amount=amount,
        balance_type=Balance.BalanceType.DEBIT,
        account_id=account.id,
        entity_id=entity.id,
    )
    session.add(balance)
    session.flush()
    return balance


def test_future_dated_balance_excluded_from_schedule(session, entity, currency):
    """M8: a Balance dated after the report end date is excluded, so no
    negative age and no 'current' bucket entry can arise from it."""
    year = datetime.now().year
    entity.mid_year_balances = True
    session.commit()
    account = _receivable_account(session, entity, currency)
    _balance(session, entity, account, datetime(year, 9, 1), 100)

    schedule = account.statement(session, None, datetime(year, 6, 30), True)

    assert not schedule["transactions"]
    assert schedule["total_amount"] == 0
    assert schedule["uncleared_amount"] == 0


def test_mid_year_balance_only_counts_from_its_date(session, entity, currency):
    """M8: on a mid-year Balances entity, a Balance dated 1 March counts
    in a 30 June schedule (age 121 days) but not in a 31 January schedule.
    It is still part of its period's opening balance, as before."""
    year = datetime.now().year
    entity.mid_year_balances = True
    session.commit()
    account = _receivable_account(session, entity, currency)
    _balance(session, entity, account, datetime(year, 3, 1), 75)

    assert account.opening_balance(session, year) == 75

    january = account.statement(session, None, datetime(year, 1, 31), True)
    assert not january["transactions"]

    june = account.statement(session, None, datetime(year, 6, 30), True)
    assert len(june["transactions"]) == 1
    assert june["transactions"][0].age == 121
    assert june["transactions"][0].uncleared_amount == 75
    assert june["uncleared_amount"] == 75


def test_mid_year_balance_stays_in_the_books(session, entity, currency):
    """A mid-year Balance is in the account's closing balance and on the
    balance sheet: the period's opening balance is its Balances, whatever
    their date."""
    year = datetime.now().year
    entity.mid_year_balances = True
    session.commit()
    account = _receivable_account(session, entity, currency)
    _balance(session, entity, account, datetime(year, 3, 1), 75)
    session.commit()

    assert account.closing_balance(session) == 75
    assert BalanceSheet(session).balances["ASSETS"]["Receivable"] == 75


def test_each_period_opens_with_its_own_balances(session, entity, currency):
    """An outstanding amount entered again as the next period's opening
    Balance is counted once, not once per period it was entered in."""
    year = datetime.now().year
    prior_period = ReportingPeriod(
        calendar_year=year - 1,
        period_count=2,
        entity_id=entity.id,
    )
    session.add(prior_period)
    session.commit()
    account = _receivable_account(session, entity, currency)
    prior = _balance(session, entity, account, datetime(year - 2, 12, 1), 100)
    prior.reporting_period_id = prior_period.id
    session.flush()
    _balance(session, entity, account, datetime(year - 2, 12, 1), 100)

    assert account.opening_balance(session, year - 1) == 100
    assert account.opening_balance(session, year) == 100
    schedule = account.statement(session, None, datetime(year, 6, 30), True)
    assert schedule["uncleared_amount"] == 100
