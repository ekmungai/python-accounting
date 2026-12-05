"""Regression tests for refusing mixed-currency sums (M10, fix-now half).

Before this fix the reports added together accounts in different
currencies as if they were one currency. Now section_balances refuses
when the accounts it sums mix currencies, and every report refuses a
multi-currency entity up front, naming the currencies. No conversion is
built here: conversion is propose-only (plan 12.2).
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
from python_accounting.transactions import CashSale, SupplierBill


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


def test_aging_schedule_refuses_mixed_currencies(
    session, entity, currency, post_document
):
    """M10: the aging schedule adds outstanding amounts across accounts,
    so it refuses a multi-currency entity as the statements do."""
    _mixed_currency_entity(session, entity, currency, post_document)
    with pytest.raises(MixedCurrencyError) as excinfo:
        AgingSchedule(session, Account.AccountType.PAYABLE)
    assert "USD" in str(excinfo.value)
    assert "EUR" in str(excinfo.value)


@pytest.mark.parametrize(
    "report",
    [TrialBalance, BalanceSheet, IncomeStatement, CashflowStatement],
)
def test_single_currency_entity_reports_as_before(
    session, entity, currency, post_document, report
):
    """M10: a single-currency entity reports exactly as today."""
    bank = Account(
        name="Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    revenue = Account(
        name="Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([bank, revenue])
    session.flush()
    post_document(CashSale, bank, revenue, datetime.now(), "100")
    statement = report(session)
    assert statement is not None
    if report is TrialBalance:
        assert statement.result_amounts["DEBIT"] == statement.result_amounts[
            "CREDIT"
        ]
