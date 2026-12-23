# tests/test_ledger_hash_chain.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""The ledger hash chain links each Ledger record to the previous Ledger record of its Entity."""

from datetime import datetime

import pytest
from sqlalchemy import update

from python_accounting.config import Config, config
from python_accounting.models import Account, Currency, Entity, Ledger
from python_accounting.transactions import JournalEntry


@pytest.fixture
def accounts(session, entity, currency):
    """A bank and a revenue account."""
    bank = Account(
        name="Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    revenue = Account(
        name="Revenue",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([bank, revenue])
    session.commit()
    return bank, revenue


def _tamper_hash(session, ledger_id):
    session.connection().execute(
        update(Ledger).where(Ledger.id == ledger_id).values(hash="tampered")
    )
    session.expire_all()


def test_entity_chain_detects_a_changed_predecessor(
    monkeypatch, session, accounts, post_document
):
    """With the entity chain, changing a Ledger hash breaks the next Transaction's Ledgers."""
    monkeypatch.setitem(config.hashing, "chain", "entity")
    bank, revenue = accounts
    first = post_document(JournalEntry, bank, revenue, datetime.now(), "100")
    second = post_document(JournalEntry, bank, revenue, datetime.now(), "50")
    session.commit()
    assert first.is_secure(session)
    assert second.is_secure(session)

    _tamper_hash(session, max(ledger.id for ledger in first.ledgers))

    assert not first.is_secure(session)
    assert not second.is_secure(session)


def test_entity_chain_starts_from_the_salt(monkeypatch, session, accounts, post_document):
    """The first Ledger record of an Entity hashes from the salt, not another Entity's Ledgers."""
    monkeypatch.setitem(config.hashing, "chain", "entity")
    bank, revenue = accounts
    post_document(JournalEntry, bank, revenue, datetime.now(), "100")
    session.commit()

    entity2 = Entity(name="Test Entity Two")
    session.add(entity2)
    session.commit()
    session.entity = entity2
    currency2 = Currency(name="Euro", code="EUR", entity_id=entity2.id)
    session.add(currency2)
    session.commit()
    bank2 = Account(
        name="Bank Two",
        account_type=Account.AccountType.BANK,
        currency_id=currency2.id,
        entity_id=entity2.id,
    )
    revenue2 = Account(
        name="Revenue Two",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency2.id,
        entity_id=entity2.id,
    )
    session.add_all([bank2, revenue2])
    session.commit()
    first = post_document(JournalEntry, bank2, revenue2, datetime.now(), "50")
    session.commit()
    assert first.is_secure(session)

    # Entity Two's first Ledger record follows Entity One's Ledgers by id. If it hashed from
    # them, a different salt would not change its hash.
    monkeypatch.setitem(config.hashing, "salt", "a different salt")
    assert not first.is_secure(session)


def test_config_file_rejects_an_unknown_chain(tmp_path):
    """A misspelt chain in the config file raises instead of falling back to legacy."""
    config_file = tmp_path / "config.toml"
    config_file.write_text('[hashing]\nsalt = "s"\nalgorithm = "sha256"\nchain = "Entity"\n')
    with pytest.raises(ValueError):
        Config(config_file=config_file)


def test_config_file_without_a_chain_uses_legacy(tmp_path):
    """A config file from an earlier version, without a chain, still loads."""
    config_file = tmp_path / "config.toml"
    config_file.write_text('[hashing]\nsalt = "s"\nalgorithm = "sha256"\n')
    assert Config(config_file=config_file).hashing.get("chain", "legacy") == "legacy"


def test_configure_hashing_chain():
    """The chain defaults to legacy and accepts only the known values."""
    original = dict(config.hashing)
    try:
        config.configure_hashing()
        assert config.hashing["chain"] == "legacy"
        config.configure_hashing(chain="entity")
        assert config.hashing["chain"] == "entity"
        with pytest.raises(ValueError):
            config.configure_hashing(chain="other")
    finally:
        config.hashing.clear()
        config.hashing.update(original)
