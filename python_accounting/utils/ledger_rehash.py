# utils/ledger_rehash.py
# Copyright (C) 2024 - 2028 the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Re-hashes existing Ledger records when switching the hash chain (#53).

Records verify only under the chain they were hashed with, so a database hashed under
'legacy' fails verification on every Transaction once `chain` is set to 'entity'.
`rehash_ledgers` checks every Ledger record under the old chain and, only if all of them
verify, recomputes every hash under the new one. It does not commit, so the caller can
check the result first.

Every Entity is re-hashed at once. Under 'legacy' a record's predecessor is the record whose
id is one less, which can belong to any Entity, so re-hashing one Entity would break the
records of others that follow it.

Each record's `previous_hash_id` is rewritten to its predecessor under the new chain: the
previous Ledger record of the same Entity for 'entity', the previous Ledger record overall
for 'legacy', and NULL for the first record in either chain.

"""
from sqlalchemy import select, update

from python_accounting.exceptions import UnverifiedLedgersError
from python_accounting.models import Ledger

CHAINS = ("legacy", "entity")
"""(tuple): The hash chains Ledger records can be hashed under."""


def rehash_ledgers(session, from_chain: str, to_chain: str) -> int:
    """
    Re-hash every Ledger record of every Entity under a new hash chain.

    Run it while nothing else posts, then set the chain to `to_chain` before posting again,
    and commit. Set `chain` under `[hashing]` in config.toml, or call
    `config.configure_hashing(salt=config.hashing["salt"],
    algorithm=config.hashing["algorithm"], chain=to_chain)`: `configure_hashing` resets any
    salt or algorithm it isn't given, and the records are re-hashed with the configured ones.

    Args:
        session (Session): The accounting session. It is flushed, not committed.
        from_chain (str): The chain the records are hashed with now.
        to_chain (str): The chain to re-hash them under.

    Raises:
        ValueError: If either chain is not 'legacy' or 'entity'.
        UnverifiedLedgersError: If any record fails verification under `from_chain`, in
            which case nothing is changed.

    Returns:
        int: The number of Ledger records re-hashed.
    """
    for chain in (from_chain, to_chain):
        if chain not in CHAINS:
            raise ValueError(f"chain must be one of {CHAINS}, not {chain!r}")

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
        if ledger.hash != ledger.get_hash(connection, chain=from_chain)
    ]
    if failing:
        raise UnverifiedLedgersError(failing, from_chain)

    # In id order, so each record's predecessor, in either chain, already has its new hash.
    # The stored predecessor link follows the new chain, so it is tracked in the same pass:
    # per Entity for 'entity', overall for 'legacy'.
    previous_overall_id = None
    previous_by_entity = {}
    for ledger in ledgers:
        if to_chain == "entity":
            previous_hash_id = previous_by_entity.get(ledger.entity_id)
        else:
            previous_hash_id = previous_overall_id
        connection.execute(
            update(Ledger)
            .where(Ledger.id == ledger.id)
            .values(
                hash=ledger.get_hash(connection, chain=to_chain),
                previous_hash_id=previous_hash_id,
            )
        )
        previous_overall_id = ledger.id
        previous_by_entity[ledger.entity_id] = ledger.id
    for ledger in ledgers:
        session.expire(ledger, ["hash", "previous_hash_id"])
    return len(ledgers)
