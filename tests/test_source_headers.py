# tests/test_source_headers.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Every Python source file carries the project's licence header (M21)."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SOURCES = sorted(
    path
    for folder in ("python_accounting", "tests", "docs")
    for path in (ROOT / folder).rglob("*.py")
    if "_build" not in path.parts
)


@pytest.mark.parametrize("path", SOURCES, ids=lambda path: str(path.relative_to(ROOT)))
def test_source_file_has_the_licence_header(path):
    lines = path.read_text(encoding="utf-8").splitlines()[:6]
    assert lines == [
        f"# {path.relative_to(ROOT / 'python_accounting').as_posix()}"
        if path.is_relative_to(ROOT / "python_accounting")
        else f"# {path.relative_to(ROOT).as_posix()}",
        "# Copyright (C) 2024 - present the PythonAccounting authors and contributors",
        "# <see AUTHORS file>",
        "#",
        "# This module is part of PythonAccounting and is released under",
        "# the MIT License: https://www.opensource.org/licenses/mit-license.php",
    ]
