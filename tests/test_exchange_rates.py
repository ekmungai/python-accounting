# tests/test_exchange_rates.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Tests for exchange rates and amounts in the reporting currency (#66).

An Entity reports in USD and holds Accounts in EUR. A Transaction takes the
rate in force on its date when it is posted and keeps it; every Ledger row
keeps its amount in the Transaction's currency, the rate, and the amount in
USD. Reports add the USD amounts.
"""
from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import update

from python_accounting.exceptions import (
    InvalidExchangeRateError,
    MissingExchangeRateError,
    OverlappingExchangeRateError,
    TransactionCurrencyError,
)
from python_accounting.models import (
    Account,
    Balance,
    Currency,
    ExchangeRate,
    Ledger,
    LineItem,
    Tax,
)
from python_accounting.models.ledger import _hash_input_values
from python_accounting.reports import AgingSchedule, IncomeStatement, TrialBalance
from python_accounting.transactions import CashSale, ClientInvoice, JournalEntry
from python_accounting.utils.ledger_verification import verify_ledger

YEAR = datetime.now().year


@pytest.fixture(name="eur")
def fixture_eur(session, entity, currency):
    """Makes the Entity report in USD with multi_currency set, and returns EUR."""
    entity.currency_id = currency.id
    entity.multi_currency = True
    session.commit()
    eur = Currency(name="Euros", code="EUR", entity_id=entity.id)
    session.add(eur)
    session.commit()
    return eur


def _account(session, entity, name, account_type, currency):
    account = Account(
        name=name,
        account_type=account_type,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(account)
    session.flush()
    return account


def _rate(session, currency, rate, valid_from, valid_to=None):
    exchange_rate = ExchangeRate(
        currency_id=currency.id,
        rate=Decimal(rate),
        valid_from=valid_from,
        valid_to=valid_to,
        entity_id=currency.entity_id,
    )
    session.add(exchange_rate)
    session.flush()
    return exchange_rate


def _document(session, document_type, account, lines, date=None, **kwargs):
    """Posts a document with lines of (account, amount[, tax]) to the main account."""
    document = document_type(
        narration="Test document",
        transaction_date=date or datetime.now(),
        account_id=account.id,
        entity_id=account.entity_id,
        **kwargs,
    )
    # The line items are persisted and attached before the document
    # is added: a compound Journal Entry with a main account amount
    # and no line items yet is unbalanced and fails validation (L6).
    items = []
    for line in lines:
        line_account, amount = line[0], line[1]
        item = LineItem(
            narration="Test line",
            account_id=line_account.id,
            amount=Decimal(amount),
            entity_id=account.entity_id,
            **(line[2] if len(line) > 2 else {}),
        )
        items.append(item)
    session.add_all(items)
    session.flush()
    document.line_items.update(items)
    session.add(document)
    session.flush()
    document.post(session)
    session.commit()
    return document


def test_rate_in_force_on_a_date(session, entity, currency, eur):
    """The rate in force on a date is used; the reporting currency is 1."""
    _rate(session, eur, "1.1", datetime(YEAR, 1, 1), datetime(YEAR, 6, 30))
    _rate(session, eur, "1.2", datetime(YEAR, 7, 1))
    session.commit()

    assert ExchangeRate.get_rate(session, entity, eur.id, datetime(YEAR, 3, 1)) == Decimal("1.1")
    assert ExchangeRate.get_rate(session, entity, eur.id, datetime(YEAR, 8, 1)) == Decimal("1.2")
    assert ExchangeRate.get_rate(session, entity, currency.id, datetime(YEAR, 3, 1)) == 1
    with pytest.raises(MissingExchangeRateError) as error:
        ExchangeRate.get_rate(session, entity, eur.id, datetime(YEAR - 1, 12, 31))
    assert "EUR" in str(error.value)



def test_table_name():
    """Exchange Rates are stored in exchange_rate, like line_item and reporting_period."""
    assert ExchangeRate.__table__.name == "exchange_rate"

def test_rate_validation(session, currency, eur):
    """Rates must be positive, end after they start, be for a foreign currency
    and not overlap another rate for the same currency."""
    for kwargs in [
        {"currency": eur, "rate": "0", "valid_from": datetime(YEAR, 1, 1)},
        {"currency": eur, "rate": "-1", "valid_from": datetime(YEAR, 1, 1)},
        {
            "currency": eur,
            "rate": "1.1",
            "valid_from": datetime(YEAR, 2, 1),
            "valid_to": datetime(YEAR, 1, 1),
        },
        {"currency": currency, "rate": "1.1", "valid_from": datetime(YEAR, 1, 1)},
    ]:
        with pytest.raises(InvalidExchangeRateError):
            _rate(session, **kwargs)
        session.rollback()

    _rate(session, eur, "1.1", datetime(YEAR, 1, 1), datetime(YEAR, 6, 30))
    session.commit()
    with pytest.raises(OverlappingExchangeRateError):
        _rate(session, eur, "1.2", datetime(YEAR, 6, 30))
    session.rollback()
    with pytest.raises(OverlappingExchangeRateError):
        _rate(session, eur, "1.2", datetime(YEAR - 1, 1, 1))
    session.rollback()
    _rate(session, eur, "1.2", datetime(YEAR, 7, 1))
    session.commit()


def test_rate_needs_a_reporting_currency(session, currency):
    """An Entity with no reporting currency has nothing to convert to."""
    with pytest.raises(InvalidExchangeRateError):
        _rate(session, currency, "1.1", datetime(YEAR, 1, 1))


def test_foreign_transaction_posts_amounts_in_both_currencies(
    session, entity, currency, eur
):
    """A EUR sale to a USD revenue account posts EUR amounts, the rate, and
    USD amounts, and the rate is fixed when the sale is posted."""
    rate = _rate(session, eur, "1.1", datetime(YEAR, 1, 1))
    bank = _account(session, entity, "EUR Bank", Account.AccountType.BANK, eur)
    revenue = _account(
        session, entity, "Sales", Account.AccountType.OPERATING_REVENUE, currency
    )
    sale = _document(session, CashSale, bank, [(revenue, "100")])

    assert sale.exchange_rate == Decimal("1.1")
    for ledger in sale.ledgers:
        assert ledger.currency_id == eur.id
        assert ledger.amount == 100
        assert ledger.rate == Decimal("1.1")
        assert ledger.local_amount == 110

    assert bank.closing_balance(session) == 100
    assert bank.closing_balance(session, local=True) == 110
    # The USD account adds amounts in USD, whatever the Transaction's currency.
    assert revenue.closing_balance(session) == -110
    assert sale.contribution(session, bank) == 100
    assert sale.contribution(session, bank, local=True) == 110

    # A later change to the rate table does not change what was posted.
    rate.rate = Decimal("2")
    session.commit()
    assert bank.closing_balance(session, local=True) == 110
    assert sale.is_secure(session)


def test_rate_set_on_the_transaction_is_kept(session, entity, currency, eur):
    """A rate set by the caller is used instead of the rate table's."""
    _rate(session, eur, "1.1", datetime(YEAR, 1, 1))
    bank = _account(session, entity, "EUR Bank", Account.AccountType.BANK, eur)
    revenue = _account(
        session, entity, "Sales", Account.AccountType.OPERATING_REVENUE, currency
    )
    sale = _document(
        session, CashSale, bank, [(revenue, "100")], exchange_rate=Decimal("1.25")
    )
    assert {ledger.local_amount for ledger in sale.ledgers} == {125}


@pytest.mark.usefixtures("eur")
def test_reporting_currency_transaction_has_rate_one(session, entity, currency):
    """A Transaction in the reporting currency has a rate of 1 and needs no rate."""
    bank = _account(session, entity, "USD Bank", Account.AccountType.BANK, currency)
    revenue = _account(
        session, entity, "Sales", Account.AccountType.OPERATING_REVENUE, currency
    )
    sale = _document(session, CashSale, bank, [(revenue, "100")])
    assert sale.exchange_rate == 1
    assert {(ledger.rate, ledger.local_amount) for ledger in sale.ledgers} == {(1, 100)}

    with pytest.raises(InvalidExchangeRateError):
        _document(
            session, CashSale, bank, [(revenue, "100")], exchange_rate=Decimal("1.1")
        )


def test_missing_rate_refuses_posting(session, entity, currency, eur):
    """A foreign Transaction with no rate in force on its date is not posted."""
    bank = _account(session, entity, "EUR Bank", Account.AccountType.BANK, eur)
    revenue = _account(
        session, entity, "Sales", Account.AccountType.OPERATING_REVENUE, currency
    )
    with pytest.raises(MissingExchangeRateError):
        _document(session, CashSale, bank, [(revenue, "100")])
    session.rollback()
    assert session.query(Ledger).count() == 0


def test_account_in_a_third_currency_is_refused(session, entity, eur):
    """A EUR Transaction takes Accounts in EUR or USD only: a GBP Account's
    balance could count the amounts in neither."""
    _rate(session, eur, "1.1", datetime(YEAR, 1, 1))
    gbp = Currency(name="Pounds", code="GBP", entity_id=entity.id)
    session.add(gbp)
    session.flush()
    bank = _account(session, entity, "EUR Bank", Account.AccountType.BANK, eur)
    revenue = _account(
        session, entity, "GBP Sales", Account.AccountType.OPERATING_REVENUE, gbp
    )
    with pytest.raises(TransactionCurrencyError) as error:
        _document(session, CashSale, bank, [(revenue, "100")])
    assert "GBP" in str(error.value)


def test_tax_is_converted(session, entity, currency, eur):
    """Tax Ledgers are converted at the same rate as the line."""
    _rate(session, eur, "1.1", datetime(YEAR, 1, 1))
    bank = _account(session, entity, "EUR Bank", Account.AccountType.BANK, eur)
    revenue = _account(
        session, entity, "Sales", Account.AccountType.OPERATING_REVENUE, currency
    )
    control = _account(session, entity, "VAT", Account.AccountType.CONTROL, currency)
    tax = Tax(name="VAT", code="VAT", rate=Decimal(16), account_id=control.id, entity_id=entity.id)
    session.add(tax)
    session.flush()
    sale = _document(session, CashSale, bank, [(revenue, "100", {"tax_id": tax.id})])

    assert sale.contribution(session, bank) == 116
    assert sale.contribution(session, bank, local=True) == Decimal("127.6")
    assert control.closing_balance(session) == Decimal("-17.6")
    assert revenue.closing_balance(session) == -110


def test_compound_journal_entry_is_converted(session, entity, currency, eur):
    """Every leg of a compound Journal Entry is converted, and the entry
    balances in the reporting currency."""
    _rate(session, eur, "1.1", datetime(YEAR, 1, 1))
    bank = _account(session, entity, "EUR Bank", Account.AccountType.BANK, eur)
    eur_payable = _account(session, entity, "EUR Payable", Account.AccountType.PAYABLE, eur)
    expense = _account(
        session, entity, "Expense", Account.AccountType.OPERATING_EXPENSE, currency
    )
    reconciliation = _account(
        session, entity, "Suspense", Account.AccountType.RECONCILIATION, currency
    )
    _document(
        session,
        JournalEntry,
        bank,
        [
            (eur_payable, "100", {"credited": True}),
            (expense, "150", {"credited": False}),
            (reconciliation, "75", {"credited": True}),
        ],
        credited=False,
        main_account_amount=25,
        compound=True,
    )
    assert bank.closing_balance(session) == 25
    assert bank.closing_balance(session, local=True) == Decimal("27.5")
    assert eur_payable.closing_balance(session) == -100
    assert eur_payable.closing_balance(session, local=True) == -110
    assert expense.closing_balance(session) == 165
    assert reconciliation.closing_balance(session) == Decimal("-82.5")

    debits = sum(
        ledger.local_amount
        for ledger in session.query(Ledger).all()
        if ledger.entry_type == Balance.BalanceType.DEBIT
    )
    credit_total = sum(
        ledger.local_amount
        for ledger in session.query(Ledger).all()
        if ledger.entry_type == Balance.BalanceType.CREDIT
    )
    assert debits == credit_total == Decimal("192.5")


def test_small_rates_keep_their_precision(session, entity, currency):
    """An IDR amount at an IDR to USD rate of 0.0000578 keeps the full rate:
    rounded to 4 places it would be 0.0001, 73% too high."""
    entity.currency_id = currency.id
    entity.multi_currency = True
    session.commit()
    idr = Currency(name="Rupiah", code="IDR", entity_id=entity.id)
    session.add(idr)
    session.flush()
    _rate(session, idr, "0.0000578", datetime(YEAR, 1, 1))
    bank = _account(session, entity, "IDR Bank", Account.AccountType.BANK, idr)
    revenue = _account(
        session, entity, "Sales", Account.AccountType.OPERATING_REVENUE, currency
    )
    _document(session, CashSale, bank, [(revenue, "10000000")])
    assert bank.closing_balance(session) == 10000000
    assert bank.closing_balance(session, local=True) == 578
    assert session.query(Ledger).first().rate == Decimal("0.0000578")


def test_hash_covers_the_rate_and_local_amount(session, entity, currency, eur):
    """Rows in the reporting currency hash as before #66; converted rows also
    commit to their rate and local amount, so changing either is caught."""
    _rate(session, eur, "1.1", datetime(YEAR, 1, 1))
    usd_bank = _account(session, entity, "USD Bank", Account.AccountType.BANK, currency)
    eur_bank = _account(session, entity, "EUR Bank", Account.AccountType.BANK, eur)
    revenue = _account(
        session, entity, "Sales", Account.AccountType.OPERATING_REVENUE, currency
    )
    usd_sale = _document(session, CashSale, usd_bank, [(revenue, "100")])
    eur_sale = _document(session, CashSale, eur_bank, [(revenue, "100")])

    for ledger in usd_sale.ledgers:
        assert len(_hash_input_values(ledger, "salt")) == 11
    for ledger in eur_sale.ledgers:
        assert len(_hash_input_values(ledger, "salt")) == 13
    assert not verify_ledger(session)

    ledger_id = eur_sale.ledgers[0].id
    for values in [{"local_amount": Decimal("100")}, {"rate": Decimal("1")}]:
        original = {
            "local_amount": eur_sale.ledgers[0].local_amount,
            "rate": eur_sale.ledgers[0].rate,
        }
        session.execute(update(Ledger).where(Ledger.id == ledger_id).values(**values))
        session.expire_all()
        assert not eur_sale.is_secure(session)
        assert ledger_id in [mismatch.ledger_id for mismatch in verify_ledger(session)]
        session.execute(update(Ledger).where(Ledger.id == ledger_id).values(**original))
        session.expire_all()
        assert eur_sale.is_secure(session)


def test_balance_is_converted_once(session, entity, eur):
    """An opening Balance in EUR keeps its EUR amount and its USD amount, and
    saving it again converts the amount, not the converted amount."""
    _rate(session, eur, "1.05", datetime(YEAR - 1, 1, 1))
    bank = _account(session, entity, "EUR Bank", Account.AccountType.BANK, eur)
    balance = Balance(
        transaction_date=datetime(YEAR - 1, 12, 31),
        transaction_type=Balance.BalanceTransactions.JOURNAL_ENTRY,
        amount=Decimal(100),
        balance_type=Balance.BalanceType.DEBIT,
        account_id=bank.id,
        entity_id=entity.id,
    )
    session.add(balance)
    session.commit()
    assert balance.exchange_rate == Decimal("1.05")
    assert balance.local_amount == 105

    balance.amount = Decimal(200)
    session.commit()
    assert balance.local_amount == 210
    assert bank.opening_balance(session) == 200
    assert bank.opening_balance(session, local=True) == 210



def test_rate_is_in_force_all_of_its_last_day(session, entity, eur):
    """A rate is in force all day on its valid_to date, and a rate cannot start
    later on a day another rate ends on: rates run over whole days."""
    _rate(session, eur, "1.1", datetime(YEAR, 1, 1), datetime(YEAR, 6, 30))
    _rate(session, eur, "1.2", datetime(YEAR, 7, 1, 9, 30))
    session.commit()

    assert ExchangeRate.get_rate(
        session, entity, eur.id, datetime(YEAR, 6, 30, 15)
    ) == Decimal("1.1")
    assert ExchangeRate.get_rate(
        session, entity, eur.id, datetime(YEAR, 7, 1, 8)
    ) == Decimal("1.2")

    with pytest.raises(OverlappingExchangeRateError):
        _rate(
            session, eur, "1.3", datetime(YEAR, 6, 30, 12), datetime(YEAR, 6, 30, 23)
        )
    session.rollback()


def test_rate_follows_a_change_of_main_account(session, entity, currency, eur):
    """A Transaction saved on a USD Account and then moved to a EUR one before
    posting takes the EUR rate, not the 1 of the USD Account."""
    _rate(session, eur, "1.1", datetime(YEAR, 1, 1))
    usd_bank = _account(session, entity, "USD Bank", Account.AccountType.BANK, currency)
    eur_bank = _account(session, entity, "EUR Bank", Account.AccountType.BANK, eur)
    revenue = _account(
        session, entity, "Sales", Account.AccountType.OPERATING_REVENUE, currency
    )
    sale = CashSale(
        narration="Test document",
        transaction_date=datetime.now(),
        account_id=usd_bank.id,
        entity_id=entity.id,
    )
    session.add(sale)
    session.flush()
    item = LineItem(
        narration="Test line",
        account_id=revenue.id,
        amount=Decimal(100),
        entity_id=entity.id,
    )
    session.add(item)
    session.flush()
    sale.line_items.add(item)
    session.commit()

    sale.account_id = eur_bank.id
    session.flush()
    sale.post(session)
    session.commit()

    assert sale.exchange_rate == Decimal("1.1")
    assert {ledger.local_amount for ledger in sale.ledgers} == {110}


def test_balance_rate_follows_a_change_of_account(session, entity, currency, eur):
    """A Balance moved between a USD and a EUR Account takes the new Account's
    rate, both ways, unless the same save sets a rate."""
    _rate(session, eur, "1.05", datetime(YEAR - 1, 1, 1))
    usd_bank = _account(session, entity, "USD Bank", Account.AccountType.BANK, currency)
    eur_bank = _account(session, entity, "EUR Bank", Account.AccountType.BANK, eur)
    balance = Balance(
        transaction_date=datetime(YEAR - 1, 12, 31),
        transaction_type=Balance.BalanceTransactions.JOURNAL_ENTRY,
        amount=Decimal(100),
        balance_type=Balance.BalanceType.DEBIT,
        account_id=usd_bank.id,
        entity_id=entity.id,
    )
    session.add(balance)
    session.commit()
    assert (balance.exchange_rate, balance.local_amount) == (1, 100)

    balance.account_id = eur_bank.id
    session.commit()
    assert (balance.exchange_rate, balance.local_amount) == (Decimal("1.05"), 105)

    balance.account_id = usd_bank.id
    session.commit()
    assert (balance.exchange_rate, balance.local_amount) == (1, 100)

    balance.account_id = eur_bank.id
    balance.exchange_rate = Decimal("1.2")
    session.commit()
    assert (balance.exchange_rate, balance.local_amount) == (Decimal("1.2"), 120)

def test_reports_add_amounts_in_the_reporting_currency(session, entity, currency, eur):
    """An Entity with a reporting currency is not refused for holding EUR
    Accounts: its reports add USD amounts, and the trial balance balances."""
    _rate(session, eur, "1.1", datetime(YEAR, 1, 1))
    usd_bank = _account(session, entity, "USD Bank", Account.AccountType.BANK, currency)
    eur_bank = _account(session, entity, "EUR Bank", Account.AccountType.BANK, eur)
    revenue = _account(
        session, entity, "Sales", Account.AccountType.OPERATING_REVENUE, currency
    )
    _document(session, CashSale, usd_bank, [(revenue, "100")])
    _document(session, CashSale, eur_bank, [(revenue, "100")])

    trial_balance = TrialBalance(session)
    assert trial_balance.balances["debit"] == 210
    assert trial_balance.balances["credit"] == -210

    income_statement = IncomeStatement(session)
    assert income_statement.totals["OPERATING_REVENUES"] == -210


def test_aging_schedule_adds_amounts_in_the_reporting_currency(
    session, entity, currency, eur
):
    """Outstanding EUR and USD invoices are added in USD at each invoice's
    rate; each Account's own brackets stay in its currency."""
    _rate(session, eur, "1.1", datetime(YEAR, 1, 1))
    usd_client = _account(
        session, entity, "USD Client", Account.AccountType.RECEIVABLE, currency
    )
    eur_client = _account(
        session, entity, "EUR Client", Account.AccountType.RECEIVABLE, eur
    )
    revenue = _account(
        session, entity, "Sales", Account.AccountType.OPERATING_REVENUE, currency
    )
    _document(session, ClientInvoice, usd_client, [(revenue, "50")])
    _document(session, ClientInvoice, eur_client, [(revenue, "100")])

    schedule = AgingSchedule(session, Account.AccountType.RECEIVABLE)
    assert schedule.balances["current"] == 160
    eur_account = [a for a in schedule.accounts if a.id == eur_client.id][0]
    assert eur_account.balances["current"] == 100
