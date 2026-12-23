# tests/test_retranslation.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Tests for retranslating monetary items at the closing rate (#66).

The Entity reports in USD. At a reporting date its EUR monetary Accounts
are brought to their EUR balance times the closing rate, the difference
going to the exchange differences Account, and reversed the next day
unless the date ends the Reporting Period.
"""
from datetime import datetime
from decimal import Decimal

import pytest

from python_accounting.exceptions import (
    FloatAmountError,
    InvalidExchangeRateError,
    MissingExchangeRateError,
)
from python_accounting.models import Account, Assignment
from python_accounting.transactions import (
    CashPurchase,
    ClientInvoice,
    ClientReceipt,
    SupplierBill,
)
from python_accounting.utils.ledger_verification import verify_ledger
from python_accounting.utils.retranslation import Retranslation
from tests.test_exchange_differences import (  # pylint: disable=unused-import
    fixture_books,
)
from tests.test_exchange_rates import (  # pylint: disable=unused-import
    YEAR,
    _account,
    _document,
    _rate,
    fixture_eur,
)

MARCH_31 = datetime(YEAR, 3, 31)


@pytest.fixture(name="rates")
def fixture_rates(session, eur):
    """EUR is 1.1 USD until 30 March and 1.2 USD from 31 March."""
    _rate(session, eur, "1.1", datetime(YEAR, 1, 1), datetime(YEAR, 3, 30))
    _rate(session, eur, "1.2", MARCH_31)
    session.commit()


def _invoice(session, books, amount="100", date=datetime(YEAR, 3, 1)):
    return _document(
        session, ClientInvoice, books["client"], [(books["revenue"], amount)], date=date
    )


@pytest.mark.usefixtures("rates")
def test_receivable_retranslated_and_reversed(session, books):
    """EUR 100 invoiced at 1.1 is USD 120 at the 31 March closing rate of 1.2:
    a USD 10 gain on 31 March, reversed on 1 April."""
    _invoice(session, books)

    retranslation = Retranslation(session, MARCH_31)
    assert len(retranslation.lines) == 1
    line = retranslation.lines[0]
    assert (line.currency, line.closing_rate, line.balance) == ("EUR", Decimal("1.2"), 100)
    assert (line.local_balance, line.retranslated, line.difference) == (110, 120, 10)
    assert retranslation.total == 10
    # Building it writes nothing.
    assert books["client"].closing_balance(session, MARCH_31, local=True) == 110

    journals = retranslation.post(session)
    session.commit()
    assert len(journals) == 2
    assert books["client"].closing_balance(session, MARCH_31) == 100
    assert books["client"].closing_balance(session, MARCH_31, local=True) == 120
    assert books["exchange"].closing_balance(session, MARCH_31) == -10

    april_1 = datetime(YEAR, 4, 1)
    assert books["client"].closing_balance(session, april_1, local=True) == 110
    assert books["exchange"].closing_balance(session, april_1) == 0
    assert not verify_ledger(session)


@pytest.mark.usefixtures("rates")
def test_payable_loss(session, books):
    """EUR 50 owed at 1.1 is USD 60 at 1.2: a USD 5 loss."""
    _document(
        session,
        SupplierBill,
        books["supplier"],
        [(books["expense"], "50")],
        date=datetime(YEAR, 3, 1),
    )
    retranslation = Retranslation(session, MARCH_31)
    assert retranslation.lines[0].difference == -5
    retranslation.post(session)
    session.commit()
    assert books["supplier"].closing_balance(session, MARCH_31, local=True) == -60
    assert books["exchange"].closing_balance(session, MARCH_31) == 5


@pytest.mark.usefixtures("rates")
def test_settlement_after_retranslation_counts_once(session, books):
    """Retranslated at 31 March and received at 1.25 on 15 April, the invoice
    gains USD 15 in all: 10 at 31 March, reversed, then 15 on settlement."""
    invoice = _invoice(session, books)
    Retranslation(session, MARCH_31).post(session)
    session.commit()

    receipt = _document(
        session,
        ClientReceipt,
        books["client"],
        [(books["bank"], "100")],
        date=datetime(YEAR, 4, 15),
        exchange_rate=Decimal("1.25"),
    )
    session.add(
        Assignment(
            assignment_date=datetime(YEAR, 4, 15),
            transaction_id=receipt.id,
            assigned_id=invoice.id,
            assigned_type=invoice.__class__.__name__,
            amount=Decimal(100),
            entity_id=invoice.entity_id,
        )
    )
    session.commit()
    april_30 = datetime(YEAR, 4, 30)
    assert books["client"].closing_balance(session, april_30, local=True) == 0
    assert books["exchange"].closing_balance(session, april_30) == -15


@pytest.mark.usefixtures("rates")
def test_period_end_is_not_reversed(session, books):
    """On the last day of the Reporting Period nothing is reversed: next
    year's opening Balances carry the closing rate."""
    _invoice(session, books)
    journals = Retranslation(session, datetime(YEAR, 12, 31)).post(session)
    session.commit()
    assert len(journals) == 1
    assert books["client"].closing_balance(
        session, datetime(YEAR, 12, 31), local=True
    ) == 120


@pytest.mark.usefixtures("rates")
def test_only_monetary_accounts(session, entity, books, eur):
    """A EUR Non Current Asset stays at its historical rate, unless the
    Account says it is monetary; a monetary type can be opted out."""
    asset = _account(
        session, entity, "EUR Equipment", Account.AccountType.NON_CURRENT_ASSET, eur
    )
    _document(
        session, CashPurchase, books["bank"], [(asset, "100")], date=datetime(YEAR, 3, 1)
    )
    assert [line.account.id for line in Retranslation(session, MARCH_31).lines] == [
        books["bank"].id
    ]

    asset.monetary = True
    books["bank"].monetary = False
    session.commit()
    assert [line.account.id for line in Retranslation(session, MARCH_31).lines] == [
        asset.id
    ]


@pytest.mark.usefixtures("rates")
def test_closing_rate_given(session, books, eur):
    """A closing rate given for a currency is used instead of the table's."""
    _invoice(session, books)
    retranslation = Retranslation(session, MARCH_31, {eur.id: Decimal("1.15")})
    assert retranslation.lines[0].difference == 5


@pytest.mark.usefixtures("rates")
def test_float_closing_rate_refused(session, books, eur):
    """A float closing rate is refused, as a float Exchange Rate is, rather
    than carrying 1.3000000000000000444... into the rate and the narration."""
    _invoice(session, books)
    with pytest.raises(FloatAmountError) as excinfo:
        Retranslation(session, MARCH_31, {eur.id: 1.3})
    assert "Retranslation closing rate" in str(excinfo.value)


@pytest.mark.usefixtures("rates")
def test_posting_twice_changes_nothing(session, books):
    """Once posted, the balances are at the closing rate, so there is
    nothing left to retranslate on that date."""
    _invoice(session, books)
    Retranslation(session, MARCH_31).post(session)
    session.commit()
    assert not Retranslation(session, MARCH_31).lines
    assert not Retranslation(session, MARCH_31).post(session)


@pytest.mark.usefixtures("rates")
def test_posting_the_same_retranslation_twice_posts_once(session, books):
    """post works the differences out again, so posting the same
    Retranslation a second time, as a retry might, posts nothing more."""
    _invoice(session, books)
    retranslation = Retranslation(session, MARCH_31)
    assert len(retranslation.post(session)) == 2
    session.commit()
    assert not retranslation.post(session)
    assert not retranslation.lines
    assert books["client"].closing_balance(session, MARCH_31, local=True) == 120
    assert books["exchange"].closing_balance(session, MARCH_31) == -10


def test_missing_closing_rate(session, books, eur):
    """A balance with no closing rate to retranslate it at is refused."""
    _rate(session, eur, "1.1", datetime(YEAR, 1, 1), datetime(YEAR, 3, 30))
    session.commit()
    _invoice(session, books)
    with pytest.raises(MissingExchangeRateError):
        Retranslation(session, MARCH_31)


@pytest.mark.usefixtures("entity")
def test_needs_a_reporting_currency(session):
    """An Entity with no reporting currency has nothing to retranslate to."""
    with pytest.raises(InvalidExchangeRateError):
        Retranslation(session, MARCH_31)
