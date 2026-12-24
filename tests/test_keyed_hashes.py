# tests/test_keyed_hashes.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Ledger hashes keyed with the salt, so the salt protects every record (#82).

Unkeyed, the salt enters only an Entity's first hash: someone who can write to
the database can change a later record and recompute the hashes after it from
the stored ones. Keyed, every hash is an HMAC with the salt as its key, which
the database doesn't hold, so the recomputed chain fails verification.
"""

import hashlib
import hmac
import re
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select, update

from python_accounting.config import Config, config
from python_accounting.exceptions import UnverifiedLedgersError
from python_accounting.models import Account, Ledger
from python_accounting.models.ledger import _hash_input_values
from python_accounting.transactions import JournalEntry
from python_accounting.utils.ledger_rehash import rehash_ledgers
from python_accounting.utils.ledger_verification import verify_ledger

SECRET = "a secret salt the database doesn't hold"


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


@pytest.fixture(name="own_salt")
def fixture_own_salt(monkeypatch):
    """The entity chain with a salt of the deployment's own."""
    monkeypatch.setitem(config.hashing, "salt", SECRET)
    monkeypatch.setitem(config.hashing, "chain", "entity")
    monkeypatch.setitem(config.hashing, "keyed", False)


def _post(post_document, accounts, amounts=("100", "25", "10")) -> list:
    return [
        post_document(JournalEntry, *accounts, datetime.now(), amount)
        for amount in amounts
    ]


def _all_secure(session, documents) -> bool:
    return all(document.is_secure(session) for document in documents)


def _ledgers(session) -> list:
    return session.scalars(
        select(Ledger).order_by(Ledger.id).execution_options(ignore_isolation=True)
    ).all()


def _tamper_and_recompute(session) -> None:
    """What someone who can write to the database but lacks the salt can do: change the
    second record's amount, then recompute every hash after the first from the stored
    ones, with the configured algorithm, as an unkeyed chain is computed."""
    ledgers = _ledgers(session)
    connection = session.connection()
    connection.execute(
        update(Ledger).where(Ledger.id == ledgers[1].id).values(amount=999)
    )
    session.expire_all()
    ledgers = _ledgers(session)
    previous_hash = ledgers[0].hash
    for ledger in ledgers[1:]:
        values = _hash_input_values(ledger, previous_hash)
        previous_hash = getattr(hashlib, config.hashing["algorithm"])(
            ",".join(map(str, values)).encode()
        ).hexdigest()
        connection.execute(
            update(Ledger).where(Ledger.id == ledger.id).values(hash=previous_hash)
        )
    session.commit()
    session.expire_all()


@pytest.mark.usefixtures("own_salt")
def test_unkeyed_chain_can_be_recomputed(session, accounts, post_document):
    """The weakness #82 describes: unkeyed, a recomputed chain verifies."""
    documents = _post(post_document, accounts)
    _tamper_and_recompute(session)
    assert _all_secure(session, documents)
    assert not verify_ledger(session)


@pytest.mark.usefixtures("own_salt")
def test_keyed_chain_cannot_be_recomputed(monkeypatch, session, accounts, post_document):
    """Keyed, the same recomputation fails verification from the changed record on."""
    monkeypatch.setitem(config.hashing, "keyed", True)
    documents = _post(post_document, accounts)
    assert _all_secure(session, documents)
    assert not verify_ledger(session)

    _tamper_and_recompute(session)
    assert not _all_secure(session, documents)
    ledgers = _ledgers(session)
    flagged = {mismatch.ledger_id for mismatch in verify_ledger(session)}
    assert flagged == {ledger.id for ledger in ledgers[1:]}


@pytest.mark.usefixtures("own_salt")
def test_keyed_hash_is_an_hmac_with_the_salt(monkeypatch, session, accounts, post_document):
    """Every keyed hash, not only the first, is the HMAC of its input with the salt."""
    monkeypatch.setitem(config.hashing, "keyed", True)
    _post(post_document, accounts)
    previous_hash = SECRET
    for ledger in _ledgers(session):
        message = ",".join(map(str, _hash_input_values(ledger, previous_hash))).encode()
        assert ledger.hash == hmac.new(SECRET.encode(), message, "sha256").hexdigest()
        previous_hash = ledger.hash


@pytest.mark.usefixtures("own_salt")
def test_unkeyed_hashes_are_unchanged(session, accounts, post_document):
    """With keyed off, hashes are the plain digests they always were."""
    _post(post_document, accounts)
    previous_hash = SECRET
    for ledger in _ledgers(session):
        message = ",".join(map(str, _hash_input_values(ledger, previous_hash))).encode()
        assert ledger.hash == hashlib.sha256(message).hexdigest()
        previous_hash = ledger.hash


@pytest.mark.usefixtures("own_salt")
@pytest.mark.parametrize("chain", ["legacy", "entity"])
def test_rehash_to_keyed_and_back(monkeypatch, session, accounts, post_document, chain):
    """Existing records move to keyed hashes and back, under either chain."""
    monkeypatch.setitem(config.hashing, "chain", chain)
    documents = _post(post_document, accounts)

    rehash_ledgers(session, to_hashing={"keyed": True})
    session.commit()
    assert not _all_secure(session, documents)
    monkeypatch.setitem(config.hashing, "keyed", True)
    assert _all_secure(session, documents)
    assert not verify_ledger(session)

    rehash_ledgers(session, to_hashing={"keyed": False})
    session.commit()
    monkeypatch.setitem(config.hashing, "keyed", False)
    assert _all_secure(session, documents)


def test_rehash_to_keyed_with_a_new_salt(monkeypatch, session, accounts, post_document):
    """Records hashed under the demonstration salt move to keyed hashes with an own one."""
    monkeypatch.setitem(config.hashing, "chain", "entity")
    documents = _post(post_document, accounts)
    rehash_ledgers(session, to_hashing={"salt": SECRET, "keyed": True})
    session.commit()
    monkeypatch.setitem(config.hashing, "salt", SECRET)
    monkeypatch.setitem(config.hashing, "keyed", True)
    assert _all_secure(session, documents)


@pytest.mark.usefixtures("own_salt")
def test_rehash_from_keyed_needs_the_salt(monkeypatch, session, accounts, post_document):
    """Without the salt they were keyed with, keyed records can't be re-hashed."""
    monkeypatch.setitem(config.hashing, "keyed", True)
    _post(post_document, accounts)
    with pytest.raises(UnverifiedLedgersError) as error:
        rehash_ledgers(
            session, from_hashing={"salt": "a guess"}, to_hashing={"salt": "a guess"}
        )
    assert "keyed" in str(error.value)


@pytest.mark.usefixtures("own_salt")
def test_erase_under_keyed(monkeypatch, session, accounts, post_document):
    """Erasing a Ledger record re-hashes the records after it, keyed."""
    monkeypatch.setitem(config.hashing, "keyed", True)
    documents = _post(post_document, accounts)
    assert session.erase(session.get(Ledger, documents[0].ledgers[-1].id)) is True
    session.commit()
    assert _all_secure(session, documents[1:])
    assert not verify_ledger(session)


@pytest.mark.usefixtures("own_salt")
def test_erase_refuses_keyed_settings_set_directly(monkeypatch, session, accounts, post_document):
    """Erasing re-hashes the records after the erased one, so it checks keyed against
    the salt before writing, however the settings were set (#82)."""
    documents = _post(post_document, accounts)
    hashes = [ledger.hash for ledger in _ledgers(session)]
    monkeypatch.setitem(config.hashing, "keyed", True)
    monkeypatch.setitem(config.hashing, "salt", "hashing salt")
    with pytest.raises(ValueError):
        session.erase(session.get(Ledger, documents[0].ledgers[-1].id))
    session.rollback()
    assert [ledger.hash for ledger in _ledgers(session)] == hashes


def _chain(session) -> list:
    """Every Ledger's id, hash and predecessor link, soft-deleted ones included."""
    return session.execute(
        select(Ledger.id, Ledger.hash, Ledger.previous_hash_id)
        .order_by(Ledger.id)
        .execution_options(ignore_isolation=True, include_deleted=True)
    ).all()


@pytest.mark.usefixtures("own_salt")
def test_refused_erase_changes_nothing(monkeypatch, session, accounts, post_document):
    """The erase is refused before the Ledger is unlinked or deleted, so a caller that
    commits after the error still has every record, link and hash as before."""
    documents = _post(post_document, accounts)
    before = _chain(session)
    victim_id = documents[0].ledgers[-1].id
    monkeypatch.setitem(config.hashing, "keyed", True)
    monkeypatch.setitem(config.hashing, "salt", "hashing salt")
    with pytest.raises(ValueError):
        session.erase(session.get(Ledger, victim_id))
    session.commit()
    session.expire_all()
    assert _chain(session) == before
    monkeypatch.setitem(config.hashing, "keyed", False)
    monkeypatch.setitem(config.hashing, "salt", SECRET)
    assert _all_secure(session, documents)
    assert not verify_ledger(session)


def test_keyed_refuses_the_demonstration_salt(session):
    """Keying with the public demonstration salt would protect nothing."""
    hashing = dict(config.hashing)
    try:
        with pytest.raises(ValueError):
            config.configure_hashing(keyed=True)
        with pytest.raises(ValueError):
            rehash_ledgers(session, to_hashing={"salt": "hashing salt", "keyed": True})
    finally:
        config.hashing.clear()
        config.hashing.update(hashing)


@pytest.mark.parametrize("keyed", ["true", 1, None])
def test_keyed_must_be_a_bool(session, keyed):
    """config.toml, configure_hashing and rehash_ledgers take only true or false."""
    hashing = dict(config.hashing)
    try:
        with pytest.raises(ValueError):
            config.configure_hashing(salt=SECRET, keyed=keyed)
        with pytest.raises(ValueError):
            rehash_ledgers(session, to_hashing={"salt": SECRET, "keyed": keyed})
    finally:
        config.hashing.clear()
        config.hashing.update(hashing)


def test_config_file(tmp_path):
    """config.toml sets keyed, and refuses it with the demonstration salt."""
    config_file = tmp_path / "config.toml"
    config_file.write_text(f'[hashing]\nsalt = "{SECRET}"\nalgorithm = "sha256"\nkeyed = true\n')
    assert Config(config_file).hashing["keyed"] is True
    config_file.write_text('[hashing]\nsalt = "hashing salt"\nalgorithm = "sha256"\nkeyed = true\n')
    with pytest.raises(ValueError):
        Config(config_file)


def _readme_keyed_steps() -> str:
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```python\n(.*?)```", readme, re.DOTALL)
    return next(block for block in blocks if '"keyed": True' in block)


def test_readme_keyed_steps(monkeypatch, session, accounts, post_document):
    """The README's steps for keying existing records, run as written."""
    monkeypatch.setenv("PYTHON_ACCOUNTING_HASH_SALT", SECRET)
    monkeypatch.setitem(config.hashing, "chain", "entity")
    documents = _post(post_document, accounts)  # under the demonstration salt
    hashing = dict(config.hashing)
    try:
        exec(_readme_keyed_steps(), {"session": session})  # pylint: disable=exec-used
        assert config.hashing == {**hashing, "salt": SECRET, "keyed": True}
        assert _all_secure(session, documents)
        assert not verify_ledger(session)
    finally:
        config.hashing.clear()
        config.hashing.update(hashing)


def _readme_config_file_step() -> str:
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    return next(
        block
        for block in re.findall(r"```toml\n(.*?)```", readme, re.DOTALL)
        if "keyed = true" in block
    )


def test_readme_config_file_step(tmp_path):
    """The README's config.toml step for keyed hashes loads, and keeping the
    salt out of the file means leaving keyed false there: keyed with the
    demonstration salt fails the import."""
    package = Path(__file__).parent.parent / "python_accounting"
    shipped = (package / "config.toml").read_text(encoding="utf-8")
    config_file = tmp_path / "config.toml"
    assert 'salt = "hashing salt"' in shipped and "keyed = false" in shipped
    config_file.write_text(shipped)
    assert Config(config_file).hashing["keyed"] is False
    step = dict(
        line.split(" = ", 1) for line in _readme_config_file_step().strip().splitlines()
    )
    assert set(step) == {"salt", "keyed"}
    edited = shipped.replace('salt = "hashing salt"', f"salt = {step['salt']}").replace(
        "keyed = false", f"keyed = {step['keyed']}"
    )
    config_file.write_text(edited)
    loaded = Config(config_file).hashing
    assert loaded["keyed"] is True and loaded["salt"] != "hashing salt"
    config_file.write_text(shipped.replace("keyed = false", "keyed = true"))
    with pytest.raises(ValueError):
        Config(config_file)


@pytest.mark.parametrize("salt", ["", "   ", 12345, None])
def test_keyed_refuses_a_blank_or_non_string_salt(session, salt, tmp_path):
    """An empty key is as public as the demonstration salt, and only a string can key."""
    hashing = dict(config.hashing)
    try:
        with pytest.raises(ValueError):
            config.configure_hashing(salt=salt, keyed=True)
        with pytest.raises(ValueError):
            rehash_ledgers(session, to_hashing={"salt": salt, "keyed": True})
    finally:
        config.hashing.clear()
        config.hashing.update(hashing)
    if isinstance(salt, int):
        config_file = tmp_path / "config.toml"
        config_file.write_text(f'[hashing]\nsalt = {salt}\nalgorithm = "sha256"\nkeyed = true\n')
        with pytest.raises(ValueError):
            Config(config_file)


@pytest.mark.parametrize(
    "settings", [{"keyed": True}, {"keyed": True, "salt": ""}, {"keyed": "no", "salt": SECRET}]
)
def test_posting_refuses_keyed_settings_set_directly(
    monkeypatch, session, accounts, settings, post_document
):
    """Settings changed on config.hashing itself, not through configure_hashing, are
    checked before the flush writes anything (#82), as a weak algorithm is (#70)."""
    for name, value in settings.items():
        monkeypatch.setitem(config.hashing, name, value)
    with pytest.raises(ValueError):
        _post(post_document, accounts)
    session.rollback()
    assert session.scalar(select(func.count()).select_from(Ledger)) == 0
