"""Regression tests for schedule Balance dates (M8).

Before this fix the schedule Balance query had no date filter at all and
was restricted to the Reporting Period containing the end date, so a
Balance dated after the end date was included with a negative age, and a
Balance entered in an earlier period was invisible to later periods'
schedules and opening balances.
"""
from datetime import datetime

from python_accounting.models import Account, Balance, ReportingPeriod, Transaction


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
    in a 30 June schedule (age 121 days) but not in a 31 January schedule,
    and not in the opening balance as at the start of the period."""
    year = datetime.now().year
    entity.mid_year_balances = True
    session.commit()
    account = _receivable_account(session, entity, currency)
    _balance(session, entity, account, datetime(year, 3, 1), 75)

    assert account.opening_balance(session, year) == 0

    january = account.statement(session, None, datetime(year, 1, 31), True)
    assert not january["transactions"]

    june = account.statement(session, None, datetime(year, 6, 30), True)
    assert len(june["transactions"]) == 1
    assert june["transactions"][0].age == 121
    assert june["transactions"][0].uncleared_amount == 75
    assert june["uncleared_amount"] == 75


def test_balance_carried_across_periods(session, entity, currency):
    """M8: a Balance entered in an earlier period appears in a later
    period's schedule and opening balance without being re-entered."""
    year = datetime.now().year
    prior_period = ReportingPeriod(
        calendar_year=year - 1,
        period_count=2,
        entity_id=entity.id,
    )
    session.add(prior_period)
    session.commit()
    account = _receivable_account(session, entity, currency)
    balance = _balance(session, entity, account, datetime(year - 2, 12, 1), 50)
    # Simulate entry in the earlier period: the Balance keeps its date
    # (before that period's start) and takes that period's id.
    balance.reporting_period_id = prior_period.id
    session.flush()

    assert account.opening_balance(session, year - 1) == 50
    assert account.opening_balance(session, year) == 50

    schedule = account.statement(session, None, datetime(year, 6, 30), True)
    assert len(schedule["transactions"]) == 1
    assert schedule["transactions"][0].uncleared_amount == 50
    assert schedule["uncleared_amount"] == 50
