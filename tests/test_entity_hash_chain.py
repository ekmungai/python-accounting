"""Per-entity Ledger hash chain (C1, H1, M1, M4).

Ports the live C1 probe: three CashSales post six ledger rows, and
every row's predecessor must be a Ledger of the same Entity — never
the row at ``id - 1`` in the shared recyclable id space, which is
very often a LineItem or another non-Ledger row.
"""

from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import select, update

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
from python_accounting.utils.ledger_verification import rehash_ledgers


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


def test_hash_is_sensitive_to_microseconds(session, entity, currency):
    """The full transaction date is hashed: one microsecond changes it."""
    bank, sales = _accounts(session, currency, entity)
    _post_cash_sale(session, bank, sales, "100")
    session.commit()
    ledger = _ledgers(session, entity.id)[0]
    stored = ledger.hash
    assert stored == ledger.get_hash(session.connection())

    ledger.transaction_date = ledger.transaction_date.replace(
        microsecond=(ledger.transaction_date.microsecond + 1) % 1000000
    )
    assert ledger.get_hash(session.connection()) != stored


def test_hash_covers_row_id(session, entity, currency):
    """The row id is hashed: changing only the id changes the hash.

    The chain head is used so the predecessor is the salt in both
    cases: the id is swapped in memory only (never flushed), to a
    value below every Ledger id, so the predecessor lookup still
    finds nothing and the id is the only input that changes.
    """
    bank, sales = _accounts(session, currency, entity)
    _post_cash_sale(session, bank, sales, "100")
    session.commit()
    ledger = _ledgers(session, entity.id)[0]
    assert ledger.previous_hash_id is None
    stored = ledger.get_hash(session.connection())

    ledger.id = 1
    try:
        assert ledger.get_hash(session.connection()) != stored
    finally:
        session.rollback()


def test_weak_algorithm_raises_configuration_error(
    session, entity, currency, monkeypatch
):
    """md5 and sha1 are refused at the point the algorithm is read."""
    bank, sales = _accounts(session, currency, entity)
    session.commit()
    for algorithm in ("md5", "sha1"):
        monkeypatch.setitem(config.hashing, "algorithm", algorithm)
        with pytest.raises(ValueError, match="Unsupported hashing algorithm"):
            _post_cash_sale(session, bank, sales, "100")
        session.rollback()
    monkeypatch.setitem(config.hashing, "algorithm", "sha512")
    document = _post_cash_sale(session, bank, sales, "100")
    session.commit()
    assert document.is_secure(session)


def test_get_hash_return_annotation_is_str():
    """The get_hash annotation is corrected from None to str."""
    assert Ledger.get_hash.__annotations__["return"] is str


def test_rehash_repairs_stale_hashes(session, entity, currency):
    """Old (pre-fix) hashes do not verify; rehashed rows do."""
    bank, sales = _accounts(session, currency, entity)
    documents = _post_three_sales(session, bank, sales)
    ledgers = _ledgers(session, entity.id)
    assert len(ledgers) == 6

    # Simulate a pre-fix database: hashes that no longer verify and
    # no stored predecessor links.
    with session.get_bind().connect() as connection:
        connection.execute(
            update(Ledger).values(hash="stale", previous_hash_id=None)
        )
        connection.commit()
    session.expire_all()
    for document in documents:
        assert not document.is_secure(session)

    assert rehash_ledgers(session) == 6
    session.commit()
    session.expire_all()

    ledgers = _ledgers(session, entity.id)
    assert ledgers[0].previous_hash_id is None
    for previous, row in zip(ledgers, ledgers[1:]):
        assert row.previous_hash_id == previous.id
    for document in documents:
        assert document.is_secure(session)
