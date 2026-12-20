# tests/test_refuse_mixed_currency_sums.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Regression tests for refusing mixed-currency sums (M10, fix-now half).

Before this fix the reports added together accounts in different
currencies as if they were one currency. Now section_balances refuses
when the accounts it sums mix currencies, and every report refuses when
the accounts it adds together do, naming the currencies. An account in
another currency that a report leaves out, or whose balance is zero,
does not block it. There is no conversion (#66).
"""
from datetime import datetime

import pytest

from python_accounting.exceptions import MixedCurrencyError
from python_accounting.models import Account, Currency
from python_accounting.reports import (
    AgingSchedule,
    BalanceSheet,
    CashflowStatement,
    IncomeStatement,
    TrialBalance,
)
from python_accounting.transactions import (
    CashSale,
    ClientInvoice,
    JournalEntry,
    SupplierBill,
)


def _mixed_currency_entity(session, entity, currency, post_document):
    """An entity with a USD bank and revenue account and a EUR bank and
    revenue account, each with a posted 100 sale."""
    eur = Currency(name="Euros", code="EUR", entity_id=entity.id)
    session.add(eur)
    session.flush()
    usd_bank = Account(
        name="USD Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    eur_bank = Account(
        name="EUR Bank",
        account_type=Account.AccountType.BANK,
        currency_id=eur.id,
        entity_id=entity.id,
    )
    usd_revenue = Account(
        name="USD Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    eur_revenue = Account(
        name="EUR Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=eur.id,
        entity_id=entity.id,
    )
    session.add_all([usd_bank, eur_bank, usd_revenue, eur_revenue])
    session.flush()
    post_document(CashSale, usd_bank, usd_revenue, datetime.now(), "100")
    post_document(CashSale, eur_bank, eur_revenue, datetime.now(), "100")
    return usd_bank, eur_bank


@pytest.mark.parametrize(
    "report",
    [TrialBalance, BalanceSheet, IncomeStatement, CashflowStatement],
)
def test_mixed_currency_entity_raises_on_every_report(
    session, entity, currency, post_document, report
):
    """M10: a USD bank account and a EUR bank account raise on the trial
    balance, the balance sheet, the income statement, and the cashflow
    statement, with the currencies named."""
    _mixed_currency_entity(session, entity, currency, post_document)
    with pytest.raises(MixedCurrencyError) as excinfo:
        report(session)
    assert "USD" in str(excinfo.value)
    assert "EUR" in str(excinfo.value)


def test_section_balances_refuses_mixed_currencies(
    session, entity, currency, post_document
):
    """M10: section_balances refuses when the bank accounts it sums are in
    USD and EUR."""
    _mixed_currency_entity(session, entity, currency, post_document)
    with pytest.raises(MixedCurrencyError) as excinfo:
        Account.section_balances(session, [Account.AccountType.BANK])
    assert "USD" in str(excinfo.value)
    assert "EUR" in str(excinfo.value)


def test_balance_sheet_refuses_across_sections(
    session, entity, currency, post_document
):
    """M10: a USD bank account and EUR payables refuse at statement level.

    Each section is single-currency on its own (Assets in USD,
    Liabilities in EUR), so the per-section refusal in
    section_balances would pass both and the balance sheet would add
    the section totals together. The statement-level refusal is what
    stops it.
    """
    eur = Currency(name="Euros", code="EUR", entity_id=entity.id)
    session.add(eur)
    session.flush()
    usd_bank = Account(
        name="USD Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    usd_revenue = Account(
        name="USD Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    eur_payable = Account(
        name="EUR Suppliers",
        account_type=Account.AccountType.PAYABLE,
        currency_id=eur.id,
        entity_id=entity.id,
    )
    eur_expense = Account(
        name="EUR Costs",
        account_type=Account.AccountType.OPERATING_EXPENSE,
        currency_id=eur.id,
        entity_id=entity.id,
    )
    session.add_all([usd_bank, usd_revenue, eur_payable, eur_expense])
    session.flush()
    post_document(CashSale, usd_bank, usd_revenue, datetime.now(), "100")
    post_document(SupplierBill, eur_payable, eur_expense, datetime.now(), "100")

    # Each section on its own is single-currency and sums fine.
    assets = Account.section_balances(session, [Account.AccountType.BANK])
    assert assets["closing"] == 100
    liabilities = Account.section_balances(session, [Account.AccountType.PAYABLE])
    assert liabilities["closing"] == -100

    with pytest.raises(MixedCurrencyError) as excinfo:
        BalanceSheet(session)
    assert "USD" in str(excinfo.value)
    assert "EUR" in str(excinfo.value)


def _receivables(session, entity, currency, post_document, amounts):
    """One receivable account per (currency, amount) with an invoice outstanding."""
    revenue = Account(
        name="Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(revenue)
    session.flush()
    for number, (account_currency, amount) in enumerate(amounts):
        client = Account(
            name=f"Client {number}",
            account_type=Account.AccountType.RECEIVABLE,
            currency_id=account_currency.id,
            entity_id=entity.id,
        )
        session.add(client)
        session.flush()
        post_document(ClientInvoice, client, revenue, datetime.now(), amount)


def test_aging_schedule_refuses_mixed_currencies(
    session, entity, currency, post_document
):
    """M10: the aging schedule adds up the outstanding amounts of the
    accounts it reports, so it refuses when they are in two currencies."""
    eur = Currency(name="Euros", code="EUR", entity_id=entity.id)
    session.add(eur)
    session.flush()
    _receivables(session, entity, currency, post_document, [(currency, "100"), (eur, "50")])
    with pytest.raises(MixedCurrencyError) as excinfo:
        AgingSchedule(session, Account.AccountType.RECEIVABLE)
    assert "USD" in str(excinfo.value)
    assert "EUR" in str(excinfo.value)


def test_aging_schedule_ignores_other_account_types(
    session, entity, currency, post_document
):
    """A EUR bank account does not block a schedule of USD receivables."""
    eur = Currency(name="Euros", code="EUR", entity_id=entity.id)
    session.add(eur)
    session.flush()
    eur_bank = Account(
        name="EUR Bank",
        account_type=Account.AccountType.BANK,
        currency_id=eur.id,
        entity_id=entity.id,
    )
    eur_revenue = Account(
        name="EUR Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=eur.id,
        entity_id=entity.id,
    )
    session.add_all([eur_bank, eur_revenue])
    session.flush()
    post_document(CashSale, eur_bank, eur_revenue, datetime.now(), "70")
    _receivables(session, entity, currency, post_document, [(currency, "100")])

    schedule = AgingSchedule(session, Account.AccountType.RECEIVABLE)
    assert sum(schedule.balances.values()) == 100


@pytest.mark.parametrize(
    "report",
    [TrialBalance, BalanceSheet, IncomeStatement, CashflowStatement],
)
def test_unused_foreign_account_does_not_block_reports(
    session, entity, currency, post_document, report
):
    """An account in another currency with no balance is not added to
    anything, so it does not block any report."""
    entity.multi_currency = True
    eur = Currency(name="Euros", code="EUR", entity_id=entity.id)
    session.add(eur)
    session.flush()
    session.add(
        Account(
            name="EUR Bank",
            account_type=Account.AccountType.BANK,
            currency_id=eur.id,
            entity_id=entity.id,
        )
    )
    bank = Account(
        name="USD Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    revenue = Account(
        name="USD Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([bank, revenue])
    session.flush()
    post_document(CashSale, bank, revenue, datetime.now(), "100")

    assert report(session).currencies == {"USD"}


def test_balance_sheet_refuses_net_profit_in_another_currency(
    session, entity, currency, post_document
):
    """Net profit is added into equity, so a profit earned in EUR is refused
    on a balance sheet whose accounts are all in USD.

    The EUR takings are moved out of the EUR bank into a USD account in a
    EUR entry, which the USD account does not count, so every balance
    sheet section is USD on its own and only net profit is in EUR.
    """
    eur = Currency(name="Euros", code="EUR", entity_id=entity.id)
    session.add(eur)
    session.flush()
    usd_bank = Account(
        name="USD Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    usd_equity = Account(
        name="USD Capital",
        account_type=Account.AccountType.EQUITY,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    eur_bank = Account(
        name="EUR Bank",
        account_type=Account.AccountType.BANK,
        currency_id=eur.id,
        entity_id=entity.id,
    )
    eur_revenue = Account(
        name="EUR Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=eur.id,
        entity_id=entity.id,
    )
    session.add_all([usd_bank, usd_equity, eur_bank, eur_revenue])
    session.flush()
    post_document(JournalEntry, usd_equity, usd_bank, datetime.now(), "300")
    post_document(CashSale, eur_bank, eur_revenue, datetime.now(), "100")
    post_document(JournalEntry, eur_bank, usd_bank, datetime.now(), "100")

    assert Account.section_balances(session, [Account.AccountType.BANK])[
        "currencies"
    ] == {"USD"}
    with pytest.raises(MixedCurrencyError) as excinfo:
        BalanceSheet(session)
    assert "USD" in str(excinfo.value)
    assert "EUR" in str(excinfo.value)
