# tests/test_schema_setting.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""The library's tables in a database schema of their own."""

import subprocess
import sys

# In a process of its own, as the setting is read when the models are imported.
SCRIPT = """
from python_accounting.config import config
config.database["schema"] = "books"

from sqlalchemy import create_mock_engine
from python_accounting.models import Base

def show(statement, *args, **kwargs):
    print(str(statement.compile(dialect=engine.dialect)).replace("\\n", " "))

engine = create_mock_engine("postgresql+psycopg2://", show)
Base.metadata.create_all(engine, checkfirst=False)
"""


def test_every_table_and_type_is_in_the_schema():
    """Foreign keys and enumerated types as well."""
    lines = subprocess.run(
        [sys.executable, "-c", SCRIPT], capture_output=True, text=True, check=True
    ).stdout.splitlines()
    statements = [line.strip() for line in lines if line.strip()]
    created = [line for line in statements if line.startswith("CREATE T")]
    assert len(created) > 16
    for line in created:
        assert line.startswith(("CREATE TABLE books.", "CREATE TYPE books."))
        assert line.count("REFERENCES ") == line.count("REFERENCES books.")
    types = [line.split()[2] for line in created if line.startswith("CREATE TYPE")]
    assert "books.status" in types
    assert not any(f" {name.split('.')[1]} NOT NULL" in line for name in types for line in created)
