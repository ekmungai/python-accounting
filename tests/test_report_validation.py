# tests/test_report_validation.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Report dates, mixed-currency sums, compound amounts, Assignment
dates, account codes and Entity fields: each of these was accepted
silently, or summed unlike amounts, before.
"""

from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import update
from python_accounting.exceptions import (
    InvalidAssignmentAmountError,
    InvalidAssignmentDateError,
    InvalidEntityError,
    InvalidReportDateError,
    MixedCurrencyError,
    NegativeValueError,
)
from python_accounting.models import (
    Account,
    Assignment,
    Balance,
    Category,
    Currency,
    Entity,
    ReportingPeriod,
    Transaction,
)
from python_accounting.reports import (
    CashflowStatement,
    ComparativeStatement,
    IncomeStatement,
)
from python_accounting.transactions import ClientInvoice, ClientReceipt, JournalEntry

YEAR = datetime.now().year


def _account(session, entity, currency, name, account_type):
    account = Account(
        name=name,
        account_type=account_type,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(account)
    session.flush()
    return account


def test_report_end_before_start_refused(session, entity):
    """A report whose end is before its start raises, not zeros."""
    assert entity.reporting_period is not None
    with pytest.raises(InvalidReportDateError):
        IncomeStatement(session, datetime(YEAR, 12, 1), datetime(YEAR, 1, 15))


def test_report_start_later_the_same_day_allowed(session, entity):
    """The end date runs to the end of its day, so a start later
    that day is not before the end."""
    assert entity.reporting_period is not None
    report = IncomeStatement(
        session, datetime(YEAR, 6, 15, 15, 0), datetime(YEAR, 6, 15, 0, 0)
    )
    assert report.end_date.date() == datetime(YEAR, 6, 15).date()


def _sales_in_two_periods(session, entity, currency, post_document):
    """A 100 sale last December and a 40 sale this January, with
    last year's Reporting Period still adjusting. Returns the
    receivable Account."""
    session.add(
        ReportingPeriod(
            calendar_year=YEAR - 1,
            period_count=0,
            entity_id=entity.id,
            status=ReportingPeriod.Status.ADJUSTING,
        )
    )
    session.commit()
    receivable = _account(
        session, entity, currency, "Receivable", Account.AccountType.RECEIVABLE
    )
    sales = _account(
        session, entity, currency, "Sales", Account.AccountType.OPERATING_REVENUE
    )
    # Only Journal Entries can be recorded in an adjusting period.
    # A Journal Entry credits its main Account, here Sales.
    post_document(JournalEntry, sales, receivable, datetime(YEAR - 1, 12, 10), "100")
    post_document(ClientInvoice, receivable, sales, datetime(YEAR, 1, 10), "40")
    return receivable


def test_report_range_across_periods_refused(
    session, entity, currency, post_document
):
    """Figures with opening balances cover one Reporting Period:
    the opening balances come from the end date's period, and would
    be added to the earlier period's Transactions."""
    receivable = _sales_in_two_periods(session, entity, currency, post_document)
    start, end = datetime(YEAR - 1, 12, 1), datetime(YEAR, 1, 31)
    with pytest.raises(InvalidReportDateError):
        CashflowStatement(session, start, end)
    with pytest.raises(InvalidReportDateError):
        receivable.statement(session, start, end)
    with pytest.raises(InvalidReportDateError):
        Account.section_balances(
            session, [Account.AccountType.RECEIVABLE], start, end
        )


def test_movements_across_periods_allowed(session, entity, currency, post_document):
    """Movements have no opening balance, so an income statement and
    a balance movement add up over a range spanning two Reporting
    Periods, as they did before."""
    receivable = _sales_in_two_periods(session, entity, currency, post_document)
    start, end = datetime(YEAR - 1, 12, 1), datetime(YEAR, 1, 31)
    report = IncomeStatement(session, start, end)
    assert report.result_amounts["TOTAL_REVENUE"] == 140
    assert receivable.balance_movement(session, start, end) == 140
    movement = Account.section_balances(
        session, [Account.AccountType.RECEIVABLE], start, end, False
    )
    assert movement["closing"] == 140
    comparative = ComparativeStatement(session, IncomeStatement, start, end)
    assert comparative.reports[0].result_amounts["TOTAL_REVENUE"] == 140


def test_comparative_range_across_periods_refused(session, entity):
    """Comparative columns are single-period reports, so a current
    range spanning two Reporting Periods is refused there too."""
    session.add(
        ReportingPeriod(
            calendar_year=YEAR - 1,
            period_count=0,
            entity_id=entity.id,
            status=ReportingPeriod.Status.ADJUSTING,
        )
    )
    session.commit()
    with pytest.raises(InvalidReportDateError):
        ComparativeStatement(
            session,
            CashflowStatement,
            datetime(YEAR - 1, 6, 1),
            datetime(YEAR, 6, 15),
        )


def _mixed_currency_books(session, entity, currency):
    """USD and EUR receivable Accounts with opening Balances, for an
    Entity with no reporting currency. Returns the Category."""
    eur = Currency(name="Euros", code="EUR", entity_id=entity.id)
    session.add(eur)
    session.flush()
    category = Category(
        name="Receivables",
        category_account_type=Account.AccountType.RECEIVABLE,
        entity_id=entity.id,
    )
    session.add(category)
    session.flush()
    for name, cur in (("Rec USD", currency), ("Rec EUR", eur)):
        account = _account(
            session, entity, cur, name, Account.AccountType.RECEIVABLE
        )
        account.category_id = category.id
        session.add(
            Balance(
                transaction_date=datetime(YEAR - 1, 12, 1),
                transaction_type=Transaction.TransactionType.CLIENT_INVOICE,
                amount=50,
                balance_type=Balance.BalanceType.DEBIT,
                account_id=account.id,
                entity_id=entity.id,
            )
        )
    session.commit()
    return category


def test_opening_trial_balance_refuses_mixed_currencies(session, entity, currency):
    """Opening Balances in USD and EUR are not added together."""
    _mixed_currency_books(session, entity, currency)
    with pytest.raises(MixedCurrencyError):
        Balance.opening_trial_balance(session)


def test_category_balances_refuse_mixed_currencies(session, entity, currency):
    """A Category spanning USD and EUR Accounts is not totalled."""
    category = _mixed_currency_books(session, entity, currency)
    with pytest.raises(MixedCurrencyError):
        category.account_balances(session)


def test_compound_negative_main_amount_refused(session, entity, currency):
    """A compound Journal Entry main amount cannot be negative."""
    bank = _account(session, entity, currency, "Bank", Account.AccountType.BANK)
    with pytest.raises(NegativeValueError):
        session.add(
            JournalEntry(
                narration="Negative compound",
                transaction_date=datetime.now(),
                account_id=bank.id,
                compound=True,
                main_account_amount=Decimal(-100),
                entity_id=entity.id,
            )
        )
        session.flush()
    session.rollback()


def _invoice_and_receipt(
    session,
    entity,
    currency,
    post_document,
    invoice_date=None,
    receipt_date=None,
):
    receivable = _account(
        session, entity, currency, "Receivable", Account.AccountType.RECEIVABLE
    )
    sales = _account(
        session, entity, currency, "Sales", Account.AccountType.OPERATING_REVENUE
    )
    bank = _account(session, entity, currency, "Bank", Account.AccountType.BANK)
    invoice = post_document(
        ClientInvoice,
        receivable,
        sales,
        invoice_date or datetime(YEAR, 3, 1),
        "100",
    )
    receipt = post_document(
        ClientReceipt,
        receivable,
        bank,
        receipt_date or datetime(YEAR, 3, 10),
        "100",
    )
    return invoice, receipt


def _assignment(entity, receipt, invoice, date, amount):
    return Assignment(
        assignment_date=date,
        transaction_id=receipt.id,
        assigned_id=invoice.id,
        assigned_type=invoice.__class__.__name__,
        entity_id=entity.id,
        amount=amount,
    )


def test_assignment_before_assigned_document_refused(
    session, entity, currency, post_document
):
    """An Assignment dated before the invoice it clears is refused.
    Dated before the receipt is allowed: the allocation date is
    independent of the payment's ledger date."""
    invoice, receipt = _invoice_and_receipt(session, entity, currency, post_document)
    with pytest.raises(InvalidAssignmentDateError):
        session.add(
            _assignment(entity, receipt, invoice, datetime(YEAR, 2, 25), 50)
        )
        session.flush()
    session.rollback()


def test_assignment_same_day_earlier_time_allowed(
    session, entity, currency, post_document
):
    """An Assignment at midnight clears an invoice dated later that
    same day: the dates are compared by calendar day, as a receipt
    date from a date field is saved at midnight."""
    invoice, receipt = _invoice_and_receipt(
        session,
        entity,
        currency,
        post_document,
        invoice_date=datetime(YEAR, 3, 1, 15, 0),
        receipt_date=datetime(YEAR, 3, 1, 0, 0),
    )
    session.add(
        _assignment(entity, receipt, invoice, datetime(YEAR, 3, 1, 0, 0), 100)
    )
    session.commit()
    assert invoice.cleared(session) == 100


def test_bulk_assign_same_day_midnight_receipt_clears_invoice(
    session, entity, currency, post_document
):
    """bulk_assign with a receipt at midnight clears an invoice dated
    later that same day, in full."""
    invoice, receipt = _invoice_and_receipt(
        session,
        entity,
        currency,
        post_document,
        invoice_date=datetime(YEAR, 3, 1, 15, 0),
        receipt_date=datetime(YEAR, 3, 1, 0, 0),
    )
    receipt.bulk_assign(session)
    session.commit()
    assert invoice.cleared(session) == 100


def test_assignment_zero_amount_refused(session, entity, currency, post_document):
    """A zero Assignment clears nothing and is refused."""
    invoice, receipt = _invoice_and_receipt(session, entity, currency, post_document)
    with pytest.raises(InvalidAssignmentAmountError):
        session.add(
            _assignment(entity, receipt, invoice, datetime(YEAR, 3, 10), 0)
        )
        session.flush()
    session.rollback()


def test_assignment_without_date_refused(session, entity, currency, post_document):
    """An Assignment with no date is refused with a library error."""
    invoice, receipt = _invoice_and_receipt(session, entity, currency, post_document)
    with pytest.raises(InvalidAssignmentDateError):
        session.add(_assignment(entity, receipt, invoice, None, 50))
        session.flush()
    session.rollback()


def test_assignment_in_closed_period_refused(
    session, entity, currency, post_document
):
    """An Assignment dated in a closed Reporting Period is refused."""
    invoice, receipt = _invoice_and_receipt(session, entity, currency, post_document)
    entity.reporting_period.status = ReportingPeriod.Status.CLOSED
    session.commit()
    with pytest.raises(InvalidAssignmentDateError):
        session.add(
            _assignment(entity, receipt, invoice, datetime(YEAR, 3, 10), 50)
        )
        session.flush()
    session.rollback()


def test_account_code_not_reused_after_delete(session, entity, currency):
    """Deleting an Account does not free its code for the next one."""
    first = _account(session, entity, currency, "Bank One", Account.AccountType.BANK)
    second = _account(session, entity, currency, "Bank Two", Account.AccountType.BANK)
    session.commit()
    assert second.account_code == first.account_code + 1

    session.delete(second)
    session.commit()

    third = _account(session, entity, currency, "Bank Three", Account.AccountType.BANK)
    session.commit()
    assert third.account_code == second.account_code + 1


@pytest.mark.parametrize("year_start", [0, 13, True, "7"])
def test_entity_year_start_validated(session, year_start):
    """year_start must be a month number, 1 to 12."""
    session.entity = None
    with pytest.raises(InvalidEntityError):
        session.add(Entity(name="Bad Year", year_start=year_start))
        session.flush()
    session.rollback()


def test_entity_name_validated(session):
    """An Entity needs a name."""
    session.entity = None
    with pytest.raises(InvalidEntityError):
        session.add(Entity(name="  "))
        session.flush()
    session.rollback()


def test_entity_foreign_keys_must_be_its_own(session, entity, currency):
    """An Entity cannot point at another Entity's Currency, Account
    or Reporting Period."""
    assert currency.entity_id == entity.id
    session.entity = None
    entity2 = Entity(name="Test Entity Two")
    session.add(entity2)
    session.flush()
    currency2 = Currency(name="Euros", code="EUR", entity_id=entity2.id)
    session.add(currency2)
    session.commit()

    session.entity = entity
    entity.currency_id = currency2.id
    with pytest.raises(InvalidEntityError):
        session.flush()
    session.rollback()

    entity.reporting_period_id = entity2.reporting_period_id
    with pytest.raises(InvalidEntityError):
        session.flush()
    session.rollback()


def _entity_with_deleted_references(session, entity, currency):
    """Makes the Currency the Entity's reporting Currency and gives
    it an exchange differences Account, then deletes both."""
    entity.currency_id = currency.id
    entity.multi_currency = True
    session.commit()
    exchange = _account(
        session,
        entity,
        currency,
        "Exchange Differences",
        Account.AccountType.NON_OPERATING_REVENUE,
    )
    session.commit()
    entity.exchange_differences_account_id = exchange.id
    session.commit()
    session.delete(exchange)
    session.delete(currency)
    session.commit()
    return exchange


def test_entity_saved_after_its_references_are_deleted(session, entity, currency):
    """Deleting the reporting Currency or the exchange differences
    Account does not stop the Entity from being saved: only a
    reference being set is checked."""
    _entity_with_deleted_references(session, entity, currency)
    entity = session.get(Entity, entity.id)
    entity.name = "Renamed"
    session.commit()
    assert session.get(Entity, entity.id).name == "Renamed"


def test_new_period_starts_after_entity_references_are_deleted(
    session, entity, currency
):
    """The session saves the Entity when it starts a new Reporting
    Period, which a deleted reference must not block."""
    _entity_with_deleted_references(session, entity, currency)
    euros = Currency(name="Euros", code="EUR", entity_id=entity.id)
    session.add(euros)
    session.commit()
    # Move the current period back a year, as if the year had turned.
    session.execute(
        update(ReportingPeriod)
        .where(ReportingPeriod.id == entity.reporting_period_id)
        .values(calendar_year=YEAR - 1)
    )
    session.commit()
    session.expire_all()

    _account(session, entity, euros, "Bank", Account.AccountType.BANK)
    session.commit()
    assert session.get(Entity, entity.id).reporting_period.calendar_year == YEAR


def test_entity_deleted_reference_cannot_be_set(session, entity):
    """A deleted Currency cannot be made the reporting Currency."""
    euros = Currency(name="Euros", code="EUR", entity_id=entity.id)
    session.add(euros)
    session.commit()
    session.delete(euros)
    session.commit()
    entity = session.get(Entity, entity.id)
    entity.currency_id = euros.id
    with pytest.raises(InvalidEntityError):
        session.flush()
    session.rollback()
