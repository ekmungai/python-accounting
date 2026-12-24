# tests/test_verify_books.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Verification finds Ledgers that were hidden, removed or no longer add up."""

import json
from dataclasses import asdict
from decimal import Decimal

import pytest
from sqlalchemy import delete, func, select, update

from python_accounting.models import Account, Entity, Ledger, LineItem, Recyclable, Tax
from python_accounting.transactions import CashPurchase, CashSale
from python_accounting.utils.ledger_verification import (
    LedgerCheckpoint,
    TransactionMismatch,
    ledger_checkpoint,
    verify_checkpoint,
    verify_ledger,
    verify_transactions,
)


@pytest.fixture
def sales(session, tax_document):
    """Two posted cash sales of 110, tax included."""
    documents = [
        tax_document(CashSale, [("100", "1", False, "VAT", "10")])[0],
        tax_document(CashSale, [("110", "1", True, "VAT", "10")])[0],
    ]
    for document in documents:
        document.post(session)
    session.commit()
    return documents


def _run(session, statement) -> None:
    """Changes the tables directly, as someone with database access could."""
    session.connection().execute(statement)
    session.commit()


def _last_ledger(session) -> int:
    return session.scalar(select(func.max(Ledger.id)))


def test_untouched_books_verify(session, tax_document, sales):
    """Purchases, several lines, quantities and zero rates included."""
    purchase = tax_document(
        CashPurchase,
        [("33.3333", "3", False, "A", "7.5"), ("10", "1", True, "B", "16")],
    )[0]
    purchase.post(session)
    session.commit()
    assert sales
    assert not verify_ledger(session)
    assert not verify_transactions(session)
    assert verify_checkpoint(session, ledger_checkpoint(session))


def test_a_hidden_ledger_is_found(session, sales):
    """Its hash verifies, but the reports no longer count it."""
    ledger = sales[0].ledgers[0]
    _run(
        session,
        update(Recyclable.__table__)
        .where(Recyclable.__table__.c.id == ledger.id)
        .values(deleted_at=ledger.created_at),
    )
    mismatches = verify_ledger(session)
    assert len(mismatches) == 1
    mismatch = mismatches[0]
    assert (mismatch.ledger_id, mismatch.reason) == (ledger.id, "deleted")
    assert verify_transactions(session) == [
        TransactionMismatch(sales[0].id, sales[0].entity_id, "unbalanced")
    ]


def test_a_ledger_missing_from_the_end_is_found(session, sales):
    """Nothing follows it in the chain, but its Transaction does not balance."""
    checkpoint = ledger_checkpoint(session)
    _run(session, delete(Ledger.__table__).where(Ledger.id == _last_ledger(session)))

    assert not verify_ledger(session)
    assert [row.transaction_id for row in verify_transactions(session)] == [sales[1].id]
    assert not verify_checkpoint(session, checkpoint)


def test_a_posting_missing_from_the_end_is_found(session, sales):
    """With all its Ledgers gone, only the checkpoint shows that it was posted."""
    checkpoint = ledger_checkpoint(session)
    ids = sorted((row.id for row in sales[1].ledgers), reverse=True)
    for id_ in ids:
        _run(session, delete(Ledger.__table__).where(Ledger.id == id_))

    assert not verify_ledger(session)
    assert not verify_transactions(session)
    assert not verify_checkpoint(session, checkpoint)


def test_a_checkpoint_stays_valid(session, tax_document, sales):
    """Posting more does not affect it, and it survives a trip through JSON."""
    assert sales
    checkpoint = LedgerCheckpoint(**json.loads(json.dumps(asdict(ledger_checkpoint(session)))))
    assert checkpoint.count == 8
    assert checkpoint.ledger_id == _last_ledger(session)

    tax_document(CashSale, [("5", "1", False, None, None)])[0].post(session)
    session.commit()
    assert verify_checkpoint(session, checkpoint)
    assert ledger_checkpoint(session).count == 10


def test_a_checkpoint_before_anything_is_posted(session, entity):
    """There is nothing to count."""
    checkpoint = ledger_checkpoint(session, entity.id)
    assert (checkpoint.ledger_id, checkpoint.count) == (0, 0)
    assert verify_checkpoint(session, checkpoint)


def test_a_document_that_differs_from_what_was_posted(session, sales):
    """The Line Item or the Tax was changed in the database after posting."""
    (line,) = sales[0].line_items
    _run(
        session,
        update(LineItem.__table__)
        .where(LineItem.__table__.c.id == line.id)
        .values(amount=Decimal(500)),
    )
    mismatches = verify_transactions(session)
    assert len(mismatches) == 1
    mismatch = mismatches[0]
    assert (mismatch.transaction_id, mismatch.reason) == (
        sales[0].id,
        "differs from document",
    )
    _run(
        session,
        update(LineItem.__table__)
        .where(LineItem.__table__.c.id == line.id)
        .values(amount=Decimal(100)),
    )
    _run(session, update(Tax.__table__).values(rate=Decimal(20)))
    assert [row.transaction_id for row in verify_transactions(session)] == [sales[0].id]


def test_verifying_one_entity(session, entity, sales):
    """Another Entity's Transactions are checked only when it is asked for."""
    _run(session, delete(Ledger.__table__).where(Ledger.id == _last_ledger(session)))
    other = Entity(name="Other Entity")
    session.add(other)
    session.commit()
    assert not verify_transactions(session, other.id)
    session.entity = other
    assert len(verify_transactions(session, entity.id)) == 1
    assert len(verify_transactions(session)) == 1
    assert session.query(Account).count() == 0
    assert sales
