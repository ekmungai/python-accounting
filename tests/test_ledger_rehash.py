"""Re-hashing existing Ledger records when switching the hash chain (#53)."""

from datetime import datetime

import pytest
from sqlalchemy import select, update

from python_accounting.config import config
from python_accounting.exceptions import UnverifiedLedgersError
from python_accounting.models import Account, Currency, Entity, Ledger
from python_accounting.transactions import JournalEntry
from python_accounting.utils.ledger_rehash import rehash_ledgers


def _accounts(session, entity, currency):
    bank = Account(
        name=f"Bank {entity.name}",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    revenue = Account(
        name=f"Revenue {entity.name}",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([bank, revenue])
    session.commit()
    return bank, revenue


@pytest.fixture
def documents(monkeypatch, session, entity, currency, post_document):
    """Journal Entries of two Entities, posted in turn under the legacy chain, so each
    Entity's Ledger records follow the other's by id."""
    monkeypatch.setitem(config.hashing, "chain", "legacy")
    one = _accounts(session, entity, currency)

    entity2 = Entity(name="Second Entity")
    session.add(entity2)
    session.commit()
    session.entity = entity2
    currency2 = Currency(name="Euro", code="EUR", entity_id=entity2.id)
    session.add(currency2)
    session.commit()
    two = _accounts(session, entity2, currency2)

    posted = []
    for accounts, amount in ((one, "100"), (two, "50"), (one, "25"), (two, "10")):
        session.entity = session.get(Entity, accounts[0].entity_id)
        posted.append(post_document(JournalEntry, *accounts, datetime.now(), amount))
        session.commit()
    return posted


def _all_secure(session, documents) -> bool:
    return all(document.is_secure(session) for document in documents)


def _hashes(session) -> dict:
    return dict(
        session.execute(
            select(Ledger.id, Ledger.hash).execution_options(ignore_isolation=True)
        ).all()
    )


def test_legacy_to_entity(monkeypatch, session, documents):
    """After re-hashing, every Transaction of both Entities verifies under the entity chain."""
    assert _all_secure(session, documents)
    monkeypatch.setitem(config.hashing, "chain", "entity")
    assert not _all_secure(session, documents)  # what switching without re-hashing does

    try:
        assert rehash_ledgers(session, "legacy", "entity") >= 8
        session.commit()
        assert _all_secure(session, documents)
    finally:
        # On PostgreSQL and MySQL the database outlives the test (#57).
        rehash_ledgers(session, "entity", "legacy")
        session.commit()


def test_entity_to_legacy(monkeypatch, session, documents):
    """Re-hashing back to legacy restores hashes that verify under legacy."""
    before = _hashes(session)
    rehash_ledgers(session, "legacy", "entity")
    rehash_ledgers(session, "entity", "legacy")
    session.commit()
    monkeypatch.setitem(config.hashing, "chain", "legacy")
    assert _all_secure(session, documents)
    assert _hashes(session) == before


def test_refuses_when_a_record_fails_verification(session, documents):
    """A record changed outside the library fails the check, and nothing is re-hashed."""
    ledger = documents[1].ledgers[0]
    ledger_id, amount = ledger.id, ledger.amount
    session.connection().execute(
        update(Ledger).where(Ledger.id == ledger_id).values(amount=999)
    )
    session.commit()
    session.expire_all()
    before = _hashes(session)
    try:
        with pytest.raises(UnverifiedLedgersError) as error:
            rehash_ledgers(session, "legacy", "entity")
        assert error.value.ledger_ids == [ledger_id]
        assert str(ledger_id) in str(error.value)
        assert _hashes(session) == before
    finally:
        # On PostgreSQL and MySQL the database outlives the test (#57).
        session.rollback()
        session.connection().execute(
            update(Ledger).where(Ledger.id == ledger_id).values(amount=amount)
        )
        session.commit()


def test_does_not_commit(monkeypatch, session, documents):
    """The caller decides: rolling back keeps the old hashes."""
    before = _hashes(session)
    rehash_ledgers(session, "legacy", "entity")
    assert _hashes(session) != before
    session.rollback()
    assert _hashes(session) == before
    monkeypatch.setitem(config.hashing, "chain", "legacy")
    assert _all_secure(session, documents)


def test_rejects_an_unknown_chain(session):
    """A misspelt chain raises before anything is read."""
    with pytest.raises(ValueError):
        rehash_ledgers(session, "legacy", "Entity")
