# tests/test_income_statement.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

from datetime import datetime
import pytest
from python_accounting.exceptions import (
    MissingReportingPeriodError,
    MixedCurrencyError,
)
from python_accounting.models import (
    Account,
    Currency,
    Tax,
    LineItem,
    Category,
)
from python_accounting.transactions import (
    CashSale,
    ClientInvoice,
    CreditNote,
    JournalEntry,
    SupplierBill,
    CashPurchase,
)
from python_accounting.reports import IncomeStatement


def test_income_statement(session, entity, currency):
    """Tests the generation of an entity's income statement"""

    category = Category(
        name="Test Category",
        category_account_type=Account.AccountType.OPERATING_REVENUE,
        entity_id=entity.id,
    )
    session.add(category)
    session.commit()

    bank = Account(
        name="test account one",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    revenue = Account(
        name="test account two",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    control = Account(
        name="test account three",
        account_type=Account.AccountType.CONTROL,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    client = Account(
        name="test account four",
        account_type=Account.AccountType.RECEIVABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    revenue2 = Account(
        name="test account five",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        category_id=category.id,
        entity_id=entity.id,
    )
    income = Account(
        name="test account six",
        account_type=Account.AccountType.NON_OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    supplier = Account(
        name="test account seven",
        account_type=Account.AccountType.PAYABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    cogs = Account(
        name="test account eight",
        account_type=Account.AccountType.OPERATING_EXPENSE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    expense = Account(
        name="test account nine",
        account_type=Account.AccountType.DIRECT_EXPENSE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    overhead = Account(
        name="test account ten",
        account_type=Account.AccountType.OVERHEAD_EXPENSE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all(
        [
            bank,
            revenue,
            control,
            client,
            revenue2,
            income,
            supplier,
            cogs,
            expense,
            overhead,
        ]
    )
    session.flush()

    tax = Tax(
        name="Output Vat",
        code="OTPT",
        account_id=control.id,
        rate=10,
        entity_id=entity.id,
    )
    tax2 = Tax(
        name="Input Vat",
        code="INPT",
        account_id=control.id,
        rate=10,
        entity_id=entity.id,
    )
    session.add_all([tax, tax2])
    session.flush()

    # -------------------
    # Operating Revenues
    # -------------------

    # cash sale
    cash_sale = CashSale(
        narration="Test cash sale",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=entity.id,
    )
    session.add(cash_sale)
    session.commit()

    line_item1 = LineItem(
        narration="Test line item one",
        account_id=revenue.id,
        amount=200,
        tax_id=tax.id,
        entity_id=entity.id,
    )
    session.add(line_item1)
    session.flush()

    cash_sale.line_items.add(line_item1)
    session.add(cash_sale)
    session.flush()

    cash_sale.post(session)

    # client invoice
    client_invoice = ClientInvoice(
        narration="Test client invoice",
        transaction_date=datetime.now(),
        account_id=client.id,
        entity_id=entity.id,
    )
    session.add(client_invoice)
    session.commit()

    line_item2 = LineItem(
        narration="Test line item two",
        account_id=revenue2.id,
        amount=100,
        tax_id=tax.id,
        entity_id=entity.id,
    )
    session.add(line_item2)
    session.flush()

    client_invoice.line_items.add(line_item2)
    session.add(client_invoice)
    session.flush()

    client_invoice.post(session)

    # credit note
    credit_note = CreditNote(
        narration="Test credit note",
        transaction_date=datetime.now(),
        account_id=client.id,
        entity_id=entity.id,
    )
    session.add(credit_note)
    session.commit()

    line_item3 = LineItem(
        narration="Test line item three",
        account_id=revenue.id,
        amount=80,
        tax_id=tax.id,
        entity_id=entity.id,
    )
    session.add(line_item3)
    session.flush()

    credit_note.line_items.add(line_item3)
    session.add(credit_note)
    session.flush()

    credit_note.post(session)

    # -----------------------
    # Other Income
    # -----------------------

    line_item4 = LineItem(
        narration="Test line item four",
        account_id=bank.id,
        amount=50,
        entity_id=entity.id,
    )
    session.add(line_item4)
    session.flush()

    other_income = JournalEntry(
        narration="Test supplier_bill six",
        transaction_date=datetime.now(),
        account_id=income.id,
        entity_id=entity.id,
    )
    other_income.line_items.add(line_item4)
    session.add(other_income)
    other_income.post(session)

    # -------------------
    # Cost of Sales
    # -------------------

    # supplier bill
    supplier_bill = SupplierBill(
        narration="Test supplier bill",
        transaction_date=datetime.now(),
        account_id=supplier.id,
        entity_id=entity.id,
    )
    session.add(supplier_bill)
    session.commit()

    line_item5 = LineItem(
        narration="Test line item five",
        account_id=cogs.id,
        amount=100,
        tax_id=tax.id,
        entity_id=entity.id,
    )
    session.add(line_item5)
    session.flush()

    supplier_bill.line_items.add(line_item5)
    session.add(supplier_bill)
    session.flush()

    supplier_bill.post(session)

    # -------------------
    # Operating Expenses
    # -------------------

    cash_purchase = CashPurchase(
        narration="Test cash purchase",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=entity.id,
    )
    session.add(cash_purchase)
    session.commit()

    line_item6 = LineItem(
        narration="Test line item six",
        account_id=expense.id,
        amount=65,
        tax_id=tax2.id,
        entity_id=entity.id,
    )
    session.add(line_item6)
    session.flush()

    cash_purchase.line_items.add(line_item6)
    session.add(cash_purchase)
    session.flush()

    cash_purchase.post(session)

    overhead_expense = CashPurchase(
        narration="Test cash purchase 2",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=entity.id,
    )
    session.add(overhead_expense)
    session.commit()

    line_item7 = LineItem(
        narration="Test line item seven",
        account_id=overhead.id,
        amount=40,
        tax_id=tax2.id,
        entity_id=entity.id,
    )
    session.add(line_item7)
    session.flush()

    overhead_expense.line_items.add(line_item7)
    session.add(overhead_expense)
    session.flush()

    overhead_expense.post(session)

    statement = IncomeStatement(session)

    # totals
    assert statement.totals["OPERATING_REVENUES"] == -220
    assert statement.totals["NON_OPERATING_REVENUES"] == -50
    assert statement.totals["OPERATING_EXPENSES"] == 100
    assert statement.totals["NON_OPERATING_EXPENSES"] == 105

    # balances
    assert statement.balances["OPERATING_REVENUES"]["Operating Revenue"] == -220
    assert statement.balances["NON_OPERATING_REVENUES"]["Other Income"] == -50
    assert statement.balances["OPERATING_EXPENSES"]["Cost of Sales"] == 100
    assert statement.balances["NON_OPERATING_EXPENSES"]["Direct Expense"] == 65
    assert statement.balances["NON_OPERATING_EXPENSES"]["Overhead Expense"] == 40
    assert statement.balances["NON_OPERATING_REVENUES"]["Other Income"] == -50
    assert statement.balances["debit"] == 205
    assert statement.balances["credit"] == -270

    # results
    assert statement.result_amounts["TOTAL_REVENUE"] == 170
    assert statement.result_amounts["GROSS_PROFIT"] == 120
    assert statement.result_amounts["NET_PROFIT"] == 65

    print(statement)


@pytest.mark.usefixtures("entity", "currency")
def test_income_statement_error_case(session):
    """M19: an income statement for a date with no reporting period
    raises instead of rendering. The entity has a reporting period
    only for the current year, so June 1999 has none."""
    with pytest.raises(MissingReportingPeriodError):
        IncomeStatement(session, end_date=datetime(1999, 6, 30))


def test_income_statement_empty_period(session, entity, currency):
    """M19: a period with accounts but no postings renders zeros, not
    an error. The revenue account's opening balance is zero, and net
    profit is zero."""
    bank = Account(
        name="test account one",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    revenue = Account(
        name="test account two",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([bank, revenue])
    session.commit()

    statement = IncomeStatement(session)

    assert statement.totals["OPERATING_REVENUES"] == 0
    assert statement.totals["NON_OPERATING_REVENUES"] == 0
    assert statement.totals["OPERATING_EXPENSES"] == 0
    assert statement.totals["NON_OPERATING_EXPENSES"] == 0
    assert statement.result_amounts["TOTAL_REVENUE"] == 0
    assert statement.result_amounts["GROSS_PROFIT"] == 0
    assert statement.result_amounts["NET_PROFIT"] == 0
    assert revenue.opening_balance(session) == 0


def test_income_statement_multi_currency_refusal(
    session, entity, currency, post_document
):
    """M19: with no reporting currency, a multi-currency entity is
    refused, not summed. A 100 USD sale and a 100 EUR sale must raise
    MixedCurrencyError naming both currencies (M10). With a reporting
    currency the reports add converted amounts instead (#66)."""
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

    with pytest.raises(MixedCurrencyError) as excinfo:
        IncomeStatement(session)
    assert "USD" in str(excinfo.value)
    assert "EUR" in str(excinfo.value)
