# tests/test_posting_checks.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""The rules of a Transaction's type hold however it and its Line Items are built (#112)."""

from datetime import datetime
from decimal import Decimal

import pytest

from python_accounting.exceptions import (
    InvalidLineItemAccountError,
    InvalidTaxChargeError,
    InvalidTransactionFieldError,
    MissingLineItemError,
)
from python_accounting.models import Account, LineItem, Tax, Transaction
from python_accounting.transactions import (
    CashPurchase,
    CashSale,
    ClientInvoice,
    ClientReceipt,
    ContraEntry,
    CreditNote,
    DebitNote,
    JournalEntry,
    SupplierBill,
    SupplierPayment,
)
from tests.test_exchange_rates import _account

KINDS = Account.AccountType


@pytest.fixture(name="accounts")
def fixture_accounts(session, entity, currency):
    """An Account of each type used."""
    return {
        kind: _account(session, entity, kind.name, kind, currency)
        for kind in (
            KINDS.BANK,
            KINDS.RECEIVABLE,
            KINDS.PAYABLE,
            KINDS.OPERATING_REVENUE,
            KINDS.OPERATING_EXPENSE,
            KINDS.CONTROL,
        )
    }


def _draft(session, document_type, account, **kwargs):
    document = document_type(
        narration="Draft",
        transaction_date=datetime.now(),
        account_id=account.id,
        entity_id=account.entity_id,
        **kwargs,
    )
    session.add(document)
    session.flush()
    return document


def _line(session, document, account, amount="100", **kwargs):
    """A Line Item that names its Transaction by id, without being added to it."""
    line = LineItem(
        narration="Line",
        account_id=account.id,
        amount=Decimal(amount),
        transaction_id=document.id,
        entity_id=account.entity_id,
        **kwargs,
    )
    session.add(line)
    session.flush()
    return line


def test_a_line_item_by_id_needs_an_allowed_account(session, accounts):
    """A sale is not posted to an expense."""
    sale = _draft(session, CashSale, accounts[KINDS.BANK])
    _line(session, sale, accounts[KINDS.OPERATING_EXPENSE])
    with pytest.raises(InvalidLineItemAccountError):
        sale.post(session)
    session.rollback()
    assert not session.query(Transaction).all()


def test_an_account_changed_by_id_after_loading(session, accounts):
    """The Account checked is the one posted to, not the one loaded before."""
    sale = _draft(session, CashSale, accounts[KINDS.BANK])
    line = _line(session, sale, accounts[KINDS.OPERATING_REVENUE])
    assert line.account.account_type == KINDS.OPERATING_REVENUE
    line.account_id = accounts[KINDS.OPERATING_EXPENSE].id
    with pytest.raises(InvalidLineItemAccountError):
        sale.post(session)


def test_a_line_item_by_id_keeps_the_tax_rule(session, entity, accounts):
    """A Contra Entry has no Tax."""
    tax = Tax(
        name="VAT",
        code="VAT",
        rate=10,
        account_id=accounts[KINDS.CONTROL].id,
        entity_id=entity.id,
    )
    second = _account(session, entity, "Second", KINDS.BANK, accounts[KINDS.BANK].currency)
    session.add(tax)
    session.flush()
    contra = _draft(session, ContraEntry, accounts[KINDS.BANK])
    _line(session, contra, second, tax_id=tax.id)
    with pytest.raises(InvalidTaxChargeError):
        contra.post(session)


def test_a_line_item_by_id_goes_to_the_other_side(session, accounts):
    """One on the main Account's side posted 70 while the document said 0."""
    sale = _draft(session, CashSale, accounts[KINDS.BANK])
    line = _line(session, sale, accounts[KINDS.OPERATING_REVENUE], "70", credited=False)
    sale.post(session)
    session.commit()
    assert line.credited
    assert sale.amount == 70
    assert accounts[KINDS.BANK].closing_balance(session) == 70


def test_a_line_item_by_id_after_the_others_were_loaded(session, accounts):
    """It is posted with them, not left out of a posted Transaction."""
    sale = _draft(session, CashSale, accounts[KINDS.BANK])
    _line(session, sale, accounts[KINDS.OPERATING_REVENUE], "70")
    assert len(sale.line_items) == 1
    _line(session, sale, accounts[KINDS.OPERATING_REVENUE], "30")
    sale.post(session)
    session.commit()
    assert sale.amount == 100
    assert accounts[KINDS.BANK].closing_balance(session) == 100


def test_no_line_items(session, accounts):
    """Saved or not, a Transaction without Line Items is not posted."""
    sale = _draft(session, CashSale, accounts[KINDS.BANK])
    with pytest.raises(MissingLineItemError):
        sale.post(session)
    with pytest.raises(MissingLineItemError):
        CashSale(narration="Unsaved").post(session)


@pytest.mark.parametrize(
    "document_type, kind, credited",
    [
        (CashSale, KINDS.BANK, False),
        (ClientInvoice, KINDS.RECEIVABLE, False),
        (CreditNote, KINDS.RECEIVABLE, True),
        (ClientReceipt, KINDS.RECEIVABLE, True),
        (CashPurchase, KINDS.BANK, True),
        (SupplierBill, KINDS.PAYABLE, True),
        (DebitNote, KINDS.PAYABLE, False),
        (SupplierPayment, KINDS.PAYABLE, False),
        (ContraEntry, KINDS.BANK, False),
    ],
)
def test_keywords_cannot_change_what_the_type_fixes(
    session, accounts, document_type, kind, credited
):
    """Another side, type or compound is refused; the class's own side is accepted."""
    account = accounts[kind]
    assert _draft(session, document_type, account, credited=credited).credited is credited
    session.commit()
    for keyword in (
        {"credited": not credited},
        {"compound": True},
        {"transaction_type": Transaction.TransactionType.JOURNAL_ENTRY},
    ):
        with pytest.raises(InvalidTransactionFieldError, match=next(iter(keyword))):
            _draft(session, document_type, account, **keyword)
        session.rollback()

    draft = _draft(session, document_type, account)
    draft.credited = not credited
    with pytest.raises(InvalidTransactionFieldError):
        session.flush()


def test_a_journal_entry_sets_its_own_side_but_not_its_type(session, accounts):
    """Its type decides what the closing period and the schedules do with it."""
    bank = accounts[KINDS.BANK]
    assert _draft(session, JournalEntry, bank, credited=False).credited is False
    with pytest.raises(InvalidTransactionFieldError):
        _draft(
            session,
            JournalEntry,
            bank,
            transaction_type=Transaction.TransactionType.CLIENT_INVOICE,
        )
