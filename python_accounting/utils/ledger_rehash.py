# utils/ledger_rehash.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Re-hashes existing Ledger records under new hashing settings: a new hash chain (#53), a new
algorithm (#70), a new salt, or keyed hashes (#82).

Records verify only under the settings they were hashed with, so a database hashed under
'legacy' fails verification on every Transaction once `chain` is set to 'entity', and one
hashed with 'md5' fails once `algorithm` is set to 'sha256'. `rehash_ledgers` checks every
Ledger record under the old settings and, only if all of them verify, recomputes every hash
under the new ones. It does not commit, so the caller can check the result first.

Every Entity is re-hashed at once. Under 'legacy' a record's predecessor is the record whose
id is one less, which can belong to any Entity, so re-hashing one Entity would break the
records of others that follow it.

Each record's `previous_hash_id` is rewritten to the previous Ledger record of the same
Entity, NULL for an Entity's first record, under either chain: the link the library stores
when it posts, so a Ledger record is only ever linked to from its own Entity.

"""
from sqlalchemy import select, update

from python_accounting.config import (
    check_algorithm,
    check_keyed,
    check_strong_algorithm,
)
from python_accounting.exceptions import UnverifiedLedgersError
from python_accounting.models import Ledger
from python_accounting.models.ledger import hashing_settings

CHAINS = ("legacy", "entity")
"""(tuple): The hash chains Ledger records can be hashed under."""

SETTINGS = ("salt", "algorithm", "chain", "keyed")
"""(tuple): The hashing settings Ledger records can be re-hashed between."""


def _settings(hashing, chain) -> dict:
    unknown = set(hashing or {}) - set(SETTINGS)
    if unknown:
        raise ValueError(f"Unknown hashing settings {sorted(unknown)}, use {SETTINGS}")
    if chain is not None and (hashing or {}).get("chain", chain) != chain:
        raise ValueError(f"Two chains given: {chain!r} and {hashing['chain']!r}")
    settings = hashing_settings(hashing, chain)
    if settings["chain"] not in CHAINS:
        raise ValueError(f"chain must be one of {CHAINS}, not {settings['chain']!r}")
    check_algorithm(settings["algorithm"])
    if not isinstance(settings["keyed"], bool):
        raise ValueError(f"keyed must be true or false, not {settings['keyed']!r}")
    return settings


def rehash_ledgers(
    session,
    from_chain: str = None,
    to_chain: str = None,
    *,
    from_hashing: dict = None,
    to_hashing: dict = None,
) -> int:
    """
    Re-hash every Ledger record of every Entity under new hashing settings.

    The old settings are the configured ones, with any in `from_chain` and `from_hashing`
    replacing them; the new ones likewise with `to_chain` and `to_hashing`. Run it while
    nothing else posts, then configure the new settings before posting again, and commit.
    Set them under `[hashing]` in config.toml, or call `config.configure_hashing` with every
    setting: it resets any salt, algorithm, chain or keyed it isn't given.

    Args:
        session (Session): The accounting session. It is flushed, not committed.
        from_chain (str): The chain the records are hashed with now.
        to_chain (str): The chain to re-hash them under.
        from_hashing (dict): Keyword only. Any of 'salt', 'algorithm', 'chain' and 'keyed'
            the records are hashed with now, where they differ from the configured ones.
        to_hashing (dict): Keyword only. Any of 'salt', 'algorithm', 'chain' and 'keyed' to
            re-hash the records under, where they differ from the configured ones.

    Raises:
        ValueError: If a chain is not 'legacy' or 'entity', an algorithm is not one hashlib
            computes by name, a setting is unknown, a chain is given twice differently, or
            the new settings are keyed with the demonstration salt.
        WeakHashingAlgorithmError: If the new algorithm is not one new hashes may be written
            with, such as 'md5' or 'sha1'. The old one may be any.
        UnverifiedLedgersError: If any record fails verification under the old settings, in
            which case nothing is changed.

    Returns:
        int: The number of Ledger records re-hashed.
    """
    old = _settings(from_hashing, from_chain)
    new = _settings(to_hashing, to_chain)
    check_strong_algorithm(new["algorithm"])
    check_keyed(new["keyed"], new["salt"])

    session.flush()
    connection = session.connection()
    ledgers = session.scalars(
        select(Ledger)
        .order_by(Ledger.id)
        .execution_options(include_deleted=True, ignore_isolation=True)
    ).all()

    failing = [
        ledger.id
        for ledger in ledgers
        if ledger.hash != ledger.get_hash(connection, hashing=old)
    ]
    if failing:
        raise UnverifiedLedgersError(
            failing, old["chain"], algorithm=old["algorithm"], keyed=old["keyed"]
        )

    # In id order, so each record's predecessor, in either chain, already has its new hash.
    # The stored predecessor link is the previous record of the same Entity under either
    # chain, as posting stores it, so it is tracked in the same pass.
    previous_by_entity = {}
    for ledger in ledgers:
        previous_hash_id = previous_by_entity.get(ledger.entity_id)
        connection.execute(
            update(Ledger)
            .where(Ledger.id == ledger.id)
            .values(
                hash=ledger.get_hash(connection, hashing=new),
                previous_hash_id=previous_hash_id,
            )
        )
        previous_by_entity[ledger.entity_id] = ledger.id
    for ledger in ledgers:
        session.expire(ledger, ["hash", "previous_hash_id"])
    return len(ledgers)
