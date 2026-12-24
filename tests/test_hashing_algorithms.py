# tests/test_hashing_algorithms.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Weak hashing algorithms are refused for new hashes, with a way to migrate (#70).

Records hashed with a weak algorithm, before the allowlist, still verify, and
`rehash_ledgers` moves them to a strong one. Such records are made here by
letting 'md5' through the allowlist while they are posted.
"""

import re
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select

from python_accounting import config as config_module
from python_accounting.config import Config, config
from python_accounting.exceptions import UnverifiedLedgersError, WeakHashingAlgorithmError
from python_accounting.models import Account, Ledger
from python_accounting.transactions import JournalEntry
from python_accounting.utils.ledger_rehash import rehash_ledgers
from python_accounting.utils.ledger_verification import verify_ledger


@pytest.fixture(name="accounts")
def fixture_accounts(session, entity, currency):
    """A Bank and a Revenue Account."""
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


@pytest.fixture(name="md5_documents")
def fixture_md5_documents(monkeypatch, accounts, post_document):
    """Two Journal Entries hashed with 'md5', as before the allowlist; 'md5' stays
    configured but may no longer write hashes."""
    monkeypatch.setitem(config.hashing, "algorithm", "md5")
    monkeypatch.setitem(config.hashing, "chain", "entity")
    with monkeypatch.context() as patch:
        patch.setattr(config_module, "STRONG_ALGORITHMS", ("md5",))
        documents = [
            post_document(JournalEntry, *accounts, datetime.now(), amount)
            for amount in ("100", "25")
        ]
    return documents


def _ledger_count(session) -> int:
    return session.scalar(
        select(func.count(Ledger.id)).execution_options(ignore_isolation=True)
    )


def _all_secure(session, documents) -> bool:
    return all(document.is_secure(session) for document in documents)


@pytest.mark.parametrize("algorithm", ["md5", "sha1", "sha224", "sha3_224"])
def test_posting_with_a_weak_algorithm_is_refused(
    monkeypatch, session, accounts, post_document, algorithm
):
    """Posting raises before any Ledger record is written."""
    monkeypatch.setitem(config.hashing, "algorithm", algorithm)
    with pytest.raises(WeakHashingAlgorithmError) as error:
        post_document(JournalEntry, *accounts, datetime.now(), "100")
    assert f"'{algorithm}'" in str(error.value)
    assert "rehash_ledgers" in str(error.value)
    session.rollback()
    assert _ledger_count(session) == 0


@pytest.mark.parametrize("algorithm", config_module.STRONG_ALGORITHMS)
def test_posting_with_a_strong_algorithm(
    monkeypatch, session, accounts, post_document, algorithm
):
    """Every allowed algorithm posts, and its records verify."""
    monkeypatch.setitem(config.hashing, "algorithm", algorithm)
    document = post_document(JournalEntry, *accounts, datetime.now(), "100")
    assert document.is_secure(session)
    assert not verify_ledger(session)


def test_weak_hashes_still_verify(session, md5_documents):
    """Records already hashed with 'md5' verify while 'md5' is configured."""
    assert _all_secure(session, md5_documents)
    assert not verify_ledger(session)


def test_rehash_from_a_weak_algorithm(monkeypatch, session, md5_documents):
    """Re-hashed to 'sha256', the records verify under it, and posting works again."""
    assert rehash_ledgers(session, to_hashing={"algorithm": "sha256"}) == 4
    session.commit()
    assert not _all_secure(session, md5_documents)

    monkeypatch.setitem(config.hashing, "algorithm", "sha256")
    assert _all_secure(session, md5_documents)
    assert not verify_ledger(session)


def test_rehash_from_a_weak_algorithm_once_configured(
    monkeypatch, session, accounts, post_document, md5_documents
):
    """With 'sha256' configured first, the old algorithm is named in `from_hashing`."""
    monkeypatch.setitem(config.hashing, "algorithm", "sha256")
    assert not _all_secure(session, md5_documents)
    rehash_ledgers(session, from_hashing={"algorithm": "md5"})
    session.commit()
    assert _all_secure(session, md5_documents)
    document = post_document(JournalEntry, *accounts, datetime.now(), "5")
    assert document.is_secure(session)
    assert not verify_ledger(session)


def test_rehash_to_a_weak_algorithm_is_refused(session, md5_documents):
    """Nothing is read or changed."""
    before = [ledger.hash for document in md5_documents for ledger in document.ledgers]
    with pytest.raises(WeakHashingAlgorithmError):
        rehash_ledgers(session, to_hashing={"algorithm": "sha1"})
    session.rollback()
    after = [ledger.hash for document in md5_documents for ledger in document.ledgers]
    assert after == before


def test_rehash_refuses_records_that_fail_under_the_weak_algorithm(
    session, md5_documents
):
    """A changed record is not approved by the move to a strong algorithm."""
    ledger = md5_documents[0].ledgers[0]
    ledger.hash = "0" * 32
    session.commit()
    with pytest.raises(UnverifiedLedgersError) as error:
        rehash_ledgers(session, to_hashing={"algorithm": "sha256"})
    assert "with 'md5'" in str(error.value)


def test_erase_with_a_weak_algorithm_is_refused(session, md5_documents):
    """Erasing re-hashes the records after it, so it is refused too."""
    ledger = session.get(Ledger, md5_documents[0].ledgers[0].id)
    with pytest.raises(WeakHashingAlgorithmError):
        session.erase(ledger)
    session.rollback()
    assert session.get(Ledger, ledger.id) is not None


def _chain(session) -> list:
    """Every Ledger's id, hash and predecessor link, soft-deleted ones included."""
    return session.execute(
        select(Ledger.id, Ledger.hash, Ledger.previous_hash_id)
        .order_by(Ledger.id)
        .execution_options(ignore_isolation=True, include_deleted=True)
    ).all()


def test_refused_erase_with_a_weak_algorithm_changes_nothing(session, md5_documents):
    """Refused before the Ledger is unlinked or deleted: committing after the error
    leaves every record, link and hash as before, and they still verify."""
    before = _chain(session)
    with pytest.raises(WeakHashingAlgorithmError):
        session.erase(session.get(Ledger, md5_documents[0].ledgers[0].id))
    session.commit()
    session.expire_all()
    assert _chain(session) == before
    assert _all_secure(session, md5_documents)
    assert not verify_ledger(session)


def test_erasing_the_last_ledger_with_a_weak_algorithm(session, md5_documents):
    """The last Ledger of an Entity has no successors to re-hash, so nothing is hashed
    and the erase is not refused."""
    last = max(
        (ledger for document in md5_documents for ledger in document.ledgers),
        key=lambda ledger: ledger.id,
    )
    assert session.erase(last) is True
    session.commit()
    assert session.get(Ledger, last.id) is None


def test_rehash_to_a_new_salt(monkeypatch, session, accounts, post_document):
    """The salt can be changed the same way."""
    monkeypatch.setitem(config.hashing, "chain", "entity")
    documents = [post_document(JournalEntry, *accounts, datetime.now(), "100")]
    old_salt = config.hashing["salt"]
    rehash_ledgers(session, to_hashing={"salt": "a new salt"})
    session.commit()
    assert not _all_secure(session, documents)
    monkeypatch.setitem(config.hashing, "salt", "a new salt")
    assert _all_secure(session, documents)
    assert old_salt != "a new salt"


@pytest.mark.parametrize(
    "arguments",
    [
        {"to_hashing": {"algorithm": "sha-256"}},
        {"from_hashing": {"algorithm": "shake_128"}},
        {"to_hashing": {"pepper": "x"}},
        {"to_chain": "entity", "to_hashing": {"chain": "legacy"}},
        {"to_hashing": {"chain": "Entity"}},
    ],
)
def test_rehash_rejects_bad_settings(session, arguments):
    """Unknown algorithms, settings and chains, and a chain given twice, raise ValueError."""
    with pytest.raises(ValueError):
        rehash_ledgers(session, **arguments)


def test_configure_hashing_rejects_an_unknown_algorithm():
    """A misspelt algorithm fails when configured, not when posting."""
    hashing = dict(config.hashing)
    try:
        with pytest.raises(ValueError):
            config.configure_hashing(algorithm="sha-256")
    finally:
        config.hashing.clear()
        config.hashing.update(hashing)


def test_configure_hashing_accepts_a_weak_algorithm():
    """A weak algorithm can still be configured, to verify and migrate."""
    hashing = dict(config.hashing)
    try:
        config.configure_hashing(salt=hashing["salt"], algorithm="md5")
        assert config.hashing["algorithm"] == "md5"
    finally:
        config.hashing.clear()
        config.hashing.update(hashing)


def test_config_file_rejects_an_unknown_algorithm(tmp_path):
    """A config.toml naming an algorithm hashlib lacks fails to load."""
    config_file = tmp_path / "config.toml"
    config_file.write_text('[hashing]\nsalt = "s"\nalgorithm = "sha-256"\n')
    with pytest.raises(ValueError):
        Config(config_file)


def _readme_algorithm_steps() -> str:
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```python\n(.*?)```", readme, re.DOTALL)
    return next(block for block in blocks if "from_hashing" in block)


def test_readme_algorithm_steps(session, md5_documents):
    """The README's steps for leaving a weak algorithm, run as written."""
    hashing = dict(config.hashing)
    try:
        exec(_readme_algorithm_steps(), {"session": session})  # pylint: disable=exec-used
        assert config.hashing == {**hashing, "algorithm": "sha256"}
        assert _all_secure(session, md5_documents)
        assert not verify_ledger(session)
    finally:
        config.hashing.clear()
        config.hashing.update(hashing)
