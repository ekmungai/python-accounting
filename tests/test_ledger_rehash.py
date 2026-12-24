# tests/test_ledger_rehash.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Re-hashing existing Ledger records when switching the hash chain (#53)."""

import re
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import select, update

from python_accounting.config import config
from python_accounting.exceptions import UnverifiedLedgersError
from python_accounting.models import Account, Currency, Entity, Ledger
from python_accounting.transactions import JournalEntry
from python_accounting.utils.ledger_rehash import rehash_ledgers
from python_accounting.utils.ledger_verification import verify_ledger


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

    assert rehash_ledgers(session, "legacy", "entity") >= 8
    session.commit()
    assert _all_secure(session, documents)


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
    ledger_id = ledger.id
    session.connection().execute(
        update(Ledger).where(Ledger.id == ledger_id).values(amount=999)
    )
    session.commit()
    session.expire_all()
    before = _hashes(session)
    with pytest.raises(UnverifiedLedgersError) as error:
        rehash_ledgers(session, "legacy", "entity")
    assert error.value.ledger_ids == [ledger_id]
    assert str(ledger_id) in str(error.value)
    assert _hashes(session) == before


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


@pytest.fixture
def own_hashing(monkeypatch):
    """A salt and algorithm other than the defaults and the README's example."""
    monkeypatch.setitem(config.hashing, "salt", "our own salt")
    monkeypatch.setitem(config.hashing, "algorithm", "sha512")
    monkeypatch.setitem(config.hashing, "chain", "legacy")


def _readme_switch_steps() -> str:
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```python\n(.*?)```", readme, re.DOTALL)
    return next(block for block in blocks if "rehash_ledgers(session" in block)


@pytest.mark.usefixtures("own_hashing")
def test_readme_steps_keep_the_salt_and_algorithm(session, documents):
    """The README's switch steps, run as written, leave every Transaction verifying."""
    assert config.hashing["salt"] == "our own salt"
    assert _all_secure(session, documents)  # posted under the own salt and algorithm

    exec(_readme_switch_steps(), {"session": session})  # pylint: disable=exec-used

    assert config.hashing["chain"] == "entity"
    assert config.hashing["salt"] == "our own salt"
    assert config.hashing["algorithm"] == "sha512"
    assert _all_secure(session, documents)


def _links(session) -> list:
    """(id, entity_id, previous_hash_id) for every Ledger, in id order."""
    return session.execute(
        select(Ledger.id, Ledger.entity_id, Ledger.previous_hash_id)
        .order_by(Ledger.id)
        .execution_options(ignore_isolation=True)
    ).all()


def test_rehash_to_entity_fills_previous_hash_id(monkeypatch, session, documents):
    """Re-hashing to entity records each Entity's own predecessor, first records NULL."""
    assert len(documents) == 4
    # Simulate rows written before the link was recorded.
    session.connection().execute(update(Ledger).values(previous_hash_id=None))
    session.commit()
    session.expire_all()

    rehash_ledgers(session, "legacy", "entity")
    session.commit()
    session.expire_all()

    previous_by_entity = {}
    for ledger_id, entity_id, previous_hash_id in _links(session):
        assert previous_hash_id == previous_by_entity.get(entity_id)
        previous_by_entity[entity_id] = ledger_id
    monkeypatch.setitem(config.hashing, "chain", "entity")
    assert not verify_ledger(session)


def test_rehash_to_legacy_fills_previous_hash_id(monkeypatch, session, documents):
    """Re-hashing to legacy records each Entity's own predecessor, as posting does."""
    assert len(documents) == 4
    rehash_ledgers(session, "legacy", "entity")
    rehash_ledgers(session, "entity", "legacy")
    session.commit()
    session.expire_all()

    previous_by_entity = {}
    for ledger_id, entity_id, previous_hash_id in _links(session):
        assert previous_hash_id == previous_by_entity.get(entity_id)
        previous_by_entity[entity_id] = ledger_id
    monkeypatch.setitem(config.hashing, "chain", "legacy")
    assert not verify_ledger(session)


def test_erase_after_rehash_to_legacy(monkeypatch, session, documents):
    """A Ledger erased after a re-hash to legacy leaves no link pointing at it.

    The Entities' records alternate by id. A link to the previous record overall would
    cross Entities, and erasing the record it pointed at would leave another Entity's
    record linked to a missing row, which PostgreSQL and MySQL refuse.
    """
    rehash_ledgers(session, "legacy", "entity")
    rehash_ledgers(session, "entity", "legacy")
    session.commit()
    monkeypatch.setitem(config.hashing, "chain", "legacy")
    victim = session.get(Ledger, documents[0].ledgers[-1].id, ignore_isolation=True)
    victim_id = victim.id

    session.entity = session.get(Entity, victim.entity_id)
    assert session.erase(victim) is True
    session.commit()

    links = _links(session)
    assert victim_id not in {ledger_id for ledger_id, _, _ in links}
    assert victim_id not in {previous_hash_id for _, _, previous_hash_id in links}


def test_refusal_changes_no_previous_hash_id(session, documents):
    """A failed verification leaves hashes and predecessor links exactly as they were."""
    ledger = documents[1].ledgers[0]
    session.connection().execute(
        update(Ledger).where(Ledger.id == ledger.id).values(amount=999)
    )
    session.commit()
    session.expire_all()
    before_hashes = _hashes(session)
    before_links = _links(session)
    with pytest.raises(UnverifiedLedgersError):
        rehash_ledgers(session, "legacy", "entity")
    assert _hashes(session) == before_hashes
    assert _links(session) == before_links


def test_erase_relinks_a_link_from_another_entity(session, documents):
    """Erase re-points every record linked to the erased one, not only its successor."""
    victim = session.get(Ledger, documents[0].ledgers[-1].id, ignore_isolation=True)
    victim_id, new_predecessor_id = victim.id, victim.previous_hash_id
    # A link from the other Entity, as an older version or a hand edit could leave.
    other_id = documents[1].ledgers[-1].id
    session.connection().execute(
        update(Ledger).where(Ledger.id == other_id).values(previous_hash_id=victim_id)
    )
    session.commit()

    session.entity = session.get(Entity, victim.entity_id)
    assert session.erase(victim) is True
    session.commit()

    links = {ledger_id: previous_hash_id for ledger_id, _, previous_hash_id in _links(session)}
    assert victim_id not in links.values()
    assert links[other_id] == new_predecessor_id
