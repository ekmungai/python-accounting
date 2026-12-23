# tests/test_ledger_entity_index.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""The predecessor lookup of the entity hash chain is served by an index."""

import pytest
from sqlalchemy import text

from python_accounting.models import Ledger


def test_ledger_has_an_entity_id_index():
    """Ledger has an index on (entity_id, id), in that order."""
    indexes = {
        index.name: [column.name for column in index.columns]
        for index in Ledger.__table__.indexes
    }
    assert indexes.get("ix_ledger_entity_id_id") == ["entity_id", "id"]


def test_predecessor_lookup_uses_the_index(engine):
    """SQLite plans the predecessor lookup as a search of the index, not a scan of the ids."""
    if engine.dialect.name != "sqlite":
        pytest.skip("Query plans are checked on SQLite only.")
    with engine.connect() as connection:
        plan = " ".join(
            row[-1]
            for row in connection.execute(
                text(
                    "EXPLAIN QUERY PLAN SELECT hash FROM ledger "
                    "WHERE entity_id = 1 AND id < 10 ORDER BY id DESC LIMIT 1"
                )
            )
        )
    assert "ix_ledger_entity_id_id" in plan, plan
