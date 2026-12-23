# tests/test_test_database_guard.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""The test fixture must never drop an application's own tables.

It drops and recreates its tables in a persistent database, so it
reads only the library-specific PYTHON_ACCOUNTING_TEST_DATABASE_URL
(never DATABASE_URL) and refuses any database whose name contains
neither "test" nor "scratch".
"""

import pytest

from tests.conftest import _assert_safe_to_drop


def test_refuses_a_database_not_named_test_or_scratch():
    """A production-looking database name is refused, with the reason."""
    with pytest.raises(RuntimeError, match="Refusing to drop tables"):
        _assert_safe_to_drop(
            "postgresql+psycopg2://user:pass@127.0.0.1:5432/accounting"
        )


def test_allows_test_and_scratch_databases():
    """Names containing test or scratch may be dropped and recreated."""
    assert _assert_safe_to_drop(
        "mysql+mysqldb://root:root@127.0.0.1:3306/accounting_test"
    )
    assert _assert_safe_to_drop("sqlite:///scratch.db")


def test_in_memory_sqlite_needs_no_drop():
    """The in-memory default is already empty, so nothing is dropped."""
    assert not _assert_safe_to_drop("sqlite://")
    assert not _assert_safe_to_drop("sqlite:///:memory:")
