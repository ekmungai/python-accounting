# tests/test_multi_currency_entity.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Tests for Entity.multi_currency enforcement (M10).

An Entity that is not multi-currency and has a reporting currency set
takes no new Account in another currency. With multi_currency set, or
with no reporting currency set, account creation behaves as before, so
existing users are not broken. Accounts that already exist are left
alone; only creation is refused.
"""
import pytest

from python_accounting.exceptions import ForeignCurrencyAccountError
from python_accounting.models import Account, Currency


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
