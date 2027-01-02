# tests/test_multi_currency_entity.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Tests for Entity.multi_currency enforcement (M10).

An Entity that is not multi-currency and has a reporting currency set
takes no new Account in another currency. With multi_currency set, or
with no reporting currency set, account creation behaves as before.
Accounts that already exist are left alone, but take no new foreign
Transactions or Balances (#112).
"""
from datetime import datetime
from decimal import Decimal

import pytest
from dateutil.relativedelta import relativedelta

from python_accounting.exceptions import (
    ForeignCurrencyAccountError,
    ForeignCurrencyError,
)
from python_accounting.models import Account, Balance, Currency, Transaction
from python_accounting.transactions import CashSale
from tests.test_exchange_rates import _document


def _eur(session, entity):
    eur = Currency(name="Euros", code="EUR", entity_id=entity.id)
    session.add(eur)
    session.flush()
    return eur


def _account(name, currency, entity):
    return Account(
        name=name,
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )


def test_foreign_currency_account_rejected_when_not_multi_currency(
    session, entity, currency
):
    """M10: reporting in USD with multi_currency off refuses a EUR account."""
    entity.currency_id = currency.id
    session.commit()
    eur = _eur(session, entity)

    session.add(_account("EUR Bank", eur, entity))
    with pytest.raises(ForeignCurrencyAccountError) as excinfo:
        session.flush()
    assert "USD" in str(excinfo.value)
    assert "EUR" in str(excinfo.value)
    session.rollback()


def test_reporting_currency_account_allowed_when_not_multi_currency(
    session, entity, currency
):
    """M10: an account in the reporting currency is created as before."""
    entity.currency_id = currency.id
    session.commit()

    bank = _account("USD Bank", currency, entity)
    session.add(bank)
    session.flush()
    assert bank.id is not None


def test_foreign_currency_account_allowed_when_multi_currency(
    session, entity, currency
):
    """M10: multi_currency on allows accounts in other currencies."""
    entity.currency_id = currency.id
    entity.multi_currency = True
    session.commit()
    eur = _eur(session, entity)

    bank = _account("EUR Bank", eur, entity)
    session.add(bank)
    session.flush()
    assert bank.id is not None


def test_foreign_currency_account_allowed_without_reporting_currency(
    session, entity, currency
):
    """M10: no reporting currency set behaves as today, whatever
    multi_currency says, so existing users are not broken."""
    assert entity.currency_id is None
    assert not entity.multi_currency
    eur = _eur(session, entity)

    usd_bank = _account("USD Bank", currency, entity)
    eur_bank = _account("EUR Bank", eur, entity)
    session.add_all([usd_bank, eur_bank])
    session.flush()
    assert usd_bank.id is not None
    assert eur_bank.id is not None


@pytest.fixture(name="foreign")
def fixture_foreign(session, entity, currency):
    """EUR Accounts made before the Entity had a reporting currency, and a USD one."""
    eur = _eur(session, entity)
    accounts = {
        name: _typed_account(name, kind, money, entity)
        for name, kind, money in (
            ("bank", Account.AccountType.BANK, eur),
            ("sales", Account.AccountType.OPERATING_REVENUE, eur),
            ("usd bank", Account.AccountType.BANK, currency),
        )
    }
    session.add_all(accounts.values())
    session.commit()
    return accounts


def _typed_account(name, kind, currency, entity):
    account = _account(name, currency, entity)
    account.account_type = kind
    return account


def _sale(session, accounts):
    return _document(
        session,
        CashSale,
        accounts["bank"],
        [(accounts["sales"], "100")],
        exchange_rate=Decimal("1.1") if accounts["bank"].entity.currency_id else None,
    )


def test_an_existing_foreign_account_takes_no_new_entries(
    session, entity, currency, foreign
):
    """#112: the flag is checked when the Account is used, not only when it is made."""
    sale = _sale(session, foreign)
    entity.currency_id = currency.id
    session.commit()

    with pytest.raises(ForeignCurrencyError, match="a Transaction in EUR"):
        _sale(session, foreign)
    session.rollback()

    def balance():
        return Balance(
            transaction_date=datetime.now() - relativedelta(years=1),
            transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
            amount=Decimal(50),
            exchange_rate=Decimal("1.1"),
            balance_type=Balance.BalanceType.DEBIT,
            account_id=foreign["bank"].id,
            entity_id=entity.id,
        )

    with pytest.raises(ForeignCurrencyError, match="a Balance in EUR"):
        session.add(balance())
        session.flush()
    session.rollback()

    # What was posted before can be undone.
    sale.reverse(session, datetime.now())
    session.commit()
    assert foreign["bank"].closing_balance(session) == 0

    entity.multi_currency = True
    session.commit()
    session.add(balance())
    _sale(session, foreign)
    assert foreign["bank"].closing_balance(session) == 150


def test_a_saved_foreign_balance_can_still_be_edited(session, entity, currency, foreign):
    """Only a new Balance, or one moved to another Account, is checked."""
    balance = Balance(
        transaction_date=datetime.now() - relativedelta(years=1),
        transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
        amount=Decimal(50),
        balance_type=Balance.BalanceType.DEBIT,
        account_id=foreign["bank"].id,
        entity_id=entity.id,
    )
    session.add(balance)
    session.commit()
    entity.currency_id = currency.id
    session.commit()
    balance.reference = "From the old books"
    session.commit()
    assert balance.reference == "From the old books"


def test_an_account_cannot_be_moved_to_a_foreign_currency(
    session, entity, currency, foreign
):
    """#112: changing the currency is checked as creating the Account is."""
    entity.currency_id = currency.id
    session.commit()
    foreign["usd bank"].currency_id = foreign["bank"].currency_id
    with pytest.raises(ForeignCurrencyAccountError):
        session.flush()
    session.rollback()
    foreign["bank"].name = "Still Editable"
    session.commit()
