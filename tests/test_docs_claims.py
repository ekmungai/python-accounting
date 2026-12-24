# tests/test_docs_claims.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""The README and CHANGELOG must not claim there is no currency
conversion, must state the isolation boundary plainly, and must not
understate what recomputing the hash chain needs.
"""

from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_no_stale_no_conversion_claim():
    """Foreign currency conversion shipped; the docs must say so."""
    readme = (ROOT / "README.md").read_text()
    changelog = (ROOT / "CHANGELOG").read_text()
    assert "There is no conversion" not in readme
    assert "still no conversion" not in changelog


def test_isolation_boundary_is_stated():
    """Isolation is query scoping for trusted code, not a security
    boundary, and the README says so where a reader will see it."""
    readme = (ROOT / "README.md").read_text()
    assert "not a security boundary" in readme
    assert "ignore_isolation" in readme
    assert "plain SQLAlchemy Session" in readme


def test_hash_claim_does_not_understate_recomputation():
    """Recomputing hashes after a changed record does not need the
    salt; the front page must not imply that it does."""
    readme = (ROOT / "README.md").read_text()
    assert "Someone who\nknows the salt can recompute" not in readme
    assert "without knowing the salt" in readme
    front = readme.split("## Usage")[0] if "## Usage" in readme else readme[:3000]
    assert "keyed" in front
