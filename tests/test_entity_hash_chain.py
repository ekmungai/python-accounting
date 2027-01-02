# tests/test_entity_hash_chain.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Per-entity Ledger hash chain (C1, H1, M1, M4).

Ports the live C1 probe: three CashSales post six ledger rows, and
every row's predecessor must be a Ledger of the same Entity — never
the row at ``id - 1`` in the shared recyclable id space, which is
very often a LineItem or another non-Ledger row.

The hash input is the one the entity chain in #45 introduced and is
unchanged here, so existing rows keep verifying with no migration
and no rehash. What this change adds is the stored predecessor link
(``previous_hash_id``), the algorithm allowlist, and the corrected
``get_hash`` return annotation.
"""

import random
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from python_accounting.config import config
from python_accounting.database.session import get_session
from python_accounting.models import (
    Account,
    Currency,
    Entity,
    Ledger,
    LineItem,
)
from python_accounting.transactions import CashSale
from python_accounting.utils.ledger_verification import verify_ledger


def _accounts(session, currency, entity):
    bank = Account(
        name="Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    sales = Account(
        name="Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([bank, sales])
    session.flush()
    return bank, sales


def _post_cash_sale(session, bank, sales, amount, date=None):
    document = CashSale(
        narration="Chain sale",
        transaction_date=date or datetime.now(),
        account_id=bank.id,
        entity_id=bank.entity_id,
    )
    session.add(document)
    session.flush()
    line = LineItem(
        narration="Chain line",
        account_id=sales.id,
        amount=Decimal(amount),
        entity_id=bank.entity_id,
    )
    session.add(line)
    session.flush()
    document.line_items.add(line)
    session.flush()
    document.post(session)
    return document


def _post_three_sales(session, bank, sales):
    documents = [
        _post_cash_sale(session, bank, sales, amount)
        for amount in ("100", "200", "150")
    ]
    session.commit()
    return documents


def _ledgers(session, entity_id):
    return session.scalars(
        select(Ledger)
        .where(Ledger.entity_id == entity_id)
        .order_by(Ledger.id)
        .execution_options(ignore_isolation=True)
    ).all()


def test_chain_links_are_same_entity_ledgers(session, entity, currency):
    """Port of the live C1 probe: no hash falls back to the salt alone."""
    bank, sales = _accounts(session, currency, entity)
    documents = _post_three_sales(session, bank, sales)
    ledgers = _ledgers(session, entity.id)

    assert len(ledgers) == 6
    # Exactly one chain head per entity: the first Ledger has no
    # predecessor and is the only row hashed with the salt alone.
    heads = [row for row in ledgers if row.previous_hash_id is None]
    assert len(heads) == 1
    assert heads[0] is ledgers[0]
    # Every other row links to the Ledger directly before it in the
    # same entity's chain, never to the row at id - 1 (which the probe
    # showed is a LineItem for 3 of these 6 rows).
    for previous, row in zip(ledgers, ledgers[1:]):
        assert row.previous_hash_id == previous.id
        assert previous.entity_id == entity.id
    for document in documents:
        assert document.is_secure(session)


def test_two_entities_keep_separate_chains(session, engine, entity, currency):
    """Interleaved inserts keep two separate per-entity chains."""
    bank, sales = _accounts(session, currency, entity)
    session.commit()

    other_session = get_session(engine)
    other_entity = Entity(name="Other Entity")
    other_session.add(other_entity)
    other_session.commit()
    other_currency = Currency(
        name="Euros", code="EUR", entity_id=other_entity.id
    )
    other_session.add(other_currency)
    other_session.commit()
    other_bank, other_sales = _accounts(other_session, other_currency, other_entity)

    _post_cash_sale(session, bank, sales, "100")
    session.commit()
    _post_cash_sale(other_session, other_bank, other_sales, "50")
    other_session.commit()
    _post_cash_sale(session, bank, sales, "200")
    session.commit()
    _post_cash_sale(other_session, other_bank, other_sales, "75")
    other_session.commit()
    other_entity_id = other_entity.id
    other_session.close()

    first = _ledgers(session, entity.id)
    second = _ledgers(session, other_entity_id)
    assert len(first) == 4
    assert len(second) == 4
    for chain in (first, second):
        assert chain[0].previous_hash_id is None
        for previous, row in zip(chain, chain[1:]):
            assert row.previous_hash_id == previous.id
    # The chains interleave in the shared id space but never link
    # across entities.
    assert {row.id for row in first}.isdisjoint({row.id for row in second})
    assert all(
        row.previous_hash_id is None or row.previous_hash_id in {r.id for r in chain}
        for chain in (first, second)
        for row in chain
    )


def test_get_hash_takes_locking_by_position(
    monkeypatch, session, entity, currency
):
    """get_hash keeps (connection, locking, chain) by position; previous is keyword only."""
    monkeypatch.setitem(config.hashing, "chain", "entity")
    bank, sales = _accounts(session, currency, entity)
    _post_cash_sale(session, bank, sales, "100")
    session.commit()
    ledger = _ledgers(session, entity.id)[1]

    assert ledger.get_hash(session.connection(), False, "entity") == ledger.hash
    assert ledger.get_hash(session.connection(), True) == ledger.hash


def test_get_hash_return_annotation_is_str():
    """The get_hash annotation is corrected from None to str."""
    assert Ledger.get_hash.__annotations__["return"] is str


@pytest.mark.usefixtures("late_in_the_year")
def test_any_posting_sequence_verifies(
    monkeypatch, session, entity, currency
):
    """Property: any sequence of postings verifies, in chain order.

    A fixed seed generates the amounts and dates, so the sequence is
    the same on every run. Twelve postings of varying amounts and
    dates are made for one Entity under the entity chain; every
    Transaction then verifies, and the walk over the whole Entity
    reports nothing. The invariant is that posting never produces a
    row whose stored hash disagrees with a fresh recomputation.
    """
    monkeypatch.setitem(config.hashing, "chain", "entity")
    bank, sales = _accounts(session, currency, entity)
    rng = random.Random(20261210)
    base = datetime.now()
    documents = []
    for _ in range(12):
        amount = str(rng.randint(1, 99999))
        # Within the last 30 days, so every posting falls in the
        # Entity's current Reporting Period.
        date = base - timedelta(days=rng.randint(0, 30))
        documents.append(_post_cash_sale(session, bank, sales, amount, date))
    session.commit()

    ledgers = _ledgers(session, entity.id)
    assert len(ledgers) == 24
    for previous, row in zip(ledgers, ledgers[1:]):
        assert row.previous_hash_id == previous.id
    for document in documents:
        assert document.is_secure(session)
    assert not verify_ledger(session)
