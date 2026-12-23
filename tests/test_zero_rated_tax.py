# tests/test_zero_rated_tax.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""A zero rated Tax needs no Account, posts no tax and stays on the record."""

from decimal import Decimal

import pytest
from sqlalchemy import select

from python_accounting.exceptions import HangingTransactionsError
from python_accounting.models import Ledger, Tax
from python_accounting.transactions import CashSale
from python_accounting.utils.ledger_verification import verify_ledger


@pytest.mark.parametrize("with_account", [True, False])
def test_zero_rated_tax_can_be_saved(session, tax_document, with_account):
    """A Tax with a rate of 0 is saved with no Account, whether or not one is given."""
    document, control = tax_document(CashSale, [("100", "1", False, None, None)])
    tax = Tax(
        name="Zero Rated",
        code="ZERO",
        rate=0,
        account_id=control.id if with_account else None,
        entity_id=document.entity_id,
    )
    session.add(tax)
    session.commit()

    assert session.get(Tax, tax.id).account_id is None


@pytest.mark.parametrize("reporting_currency", [True, False])
@pytest.mark.parametrize("inclusive", [True, False])
def test_zero_rated_sale_posts_no_tax(
    session, entity, currency, tax_document, inclusive, reporting_currency
):
    """The sale posts its own amount only, and its Ledgers name the zero rated Tax."""
    if reporting_currency:
        entity.currency_id = currency.id
        session.commit()
    document, control = tax_document(CashSale, [("100", "1", inclusive, "ZERO", "0")])
    document.post(session)
    session.commit()

    assert document.amount == Decimal(100)
    assert document.tax["total"] == 0
    assert document.tax["taxes"]["ZERO"]["amount"] == 0
    ledgers = session.scalars(select(Ledger)).all()
    assert [ledger.amount for ledger in ledgers] == [Decimal(100)] * 2
    tax = session.scalars(select(Tax)).one()
    assert {ledger.tax_id for ledger in ledgers} == {tax.id}
    assert control.closing_balance(session) == 0
    assert not verify_ledger(session)
    with pytest.raises(HangingTransactionsError):
        session.delete(tax)


def test_zero_rated_and_taxed_lines_together(session, tax_document):
    """Only the taxed line of a mixed sale posts tax."""
    document, control = tax_document(
        CashSale,
        [("100", "1", False, "ZERO", "0"), ("50", "1", False, "VAT", "10")],
    )
    document.post(session)
    session.commit()

    assert document.amount == Decimal(155)
    assert document.account.closing_balance(session) == Decimal(155)
    assert control.closing_balance(session) == Decimal(-5)
    assert len(session.scalars(select(Ledger)).all()) == 6
