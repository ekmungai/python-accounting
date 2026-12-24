# tests/test_readme_usage.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Runs the README's Usage example from start to finish (#97).

The Python blocks of the Usage section run in order, as a reader would run
them. Each ``print(...) # value`` line must print that value, and each report
printed must show the figures the README shows under it, so the example keeps
running and its figures stay true.
"""
import re
from decimal import Decimal
from pathlib import Path

import pytest

from python_accounting.config import config

README = Path(__file__).resolve().parent.parent / "README.md"
FIGURE = re.compile(r"^print\((?P<expression>.*)\) # (?P<value>-?\d+(\.\d+)?)\b")
REPORT = re.compile(r"^print\((?P<name>\w+)\)$")


def _usage() -> str:
    readme = README.read_text(encoding="utf-8")
    return readme[readme.index("## Usage") : readme.index("### Foreign currencies")]


def _example() -> tuple[str, dict]:
    """The example's code, each printed figure an assertion, and the output the README
    shows under each report it prints, by the report's name."""
    code, shown = [], {}
    for block in re.findall(r"```python\n(.*?)```", _usage(), re.S):
        lines = block.splitlines()
        for index, line in enumerate(lines):
            figure = FIGURE.match(line)
            report = REPORT.match(line)
            if figure:
                line = (
                    f"assert Decimal(str({figure['expression']})) == "
                    f"Decimal({figure['value']!r}), {line!r}"
                )
            elif report:
                # What follows in the block is the report as printed, not code.
                shown[report["name"]] = "\n".join(lines[index + 1 :])
                code.append(f"_ = str({report['name']})")
                break
            code.append(line)
    return "\n".join(code), shown


def _code(text: str) -> list:
    """The Python blocks of a page, each printed figure an assertion."""
    code = []
    for block in re.findall(r"```python\n(.*?)```", text, re.S):
        for line in block.splitlines():
            figure = FIGURE.match(line)
            if figure:
                line = (
                    f"assert Decimal(str({figure['expression']})) == "
                    f"Decimal({figure['value']!r}), {line!r}"
                )
            code.append(line)
    return code


def _figures(text: str) -> list:
    """The report's lines, without the period (it depends on today's date), the notes the
    README adds in brackets, blank lines and spacing."""
    text = re.sub(r"\s*\(.*?\)", "", text, flags=re.S)
    return [
        " ".join(line.split())
        for line in text.splitlines()
        if line.strip() and "For the period" not in line
    ]


def test_usage_example_runs(monkeypatch):
    """The example runs through, and its figures and reports are what the README shows."""
    monkeypatch.setitem(config.database, "url", "sqlite://")
    code, shown = _example()
    assert code.count("assert ") == 4
    assert set(shown) == {
        "income_statement",
        "balance_sheet",
        "statement_of_changes_in_equity",
        "cashflow_statement",
    }
    namespace = {"Decimal": Decimal}
    exec(compile(code, str(README), "exec"), namespace)  # pylint: disable=exec-used
    for name, output in shown.items():
        assert _figures(str(namespace[name])) == _figures(output), name


DOCS = README.parent / "docs"


@pytest.mark.parametrize(
    "page", ["bulk_assignment.md", "compound_transaction.md", "tax_inclusive.md"]
)
def test_docs_examples_run(monkeypatch, page):
    """The docs examples that post carry on from the Usage section's session, Entity and
    Currency: after its first two blocks, each runs through and prints its figures."""
    monkeypatch.setitem(config.database, "url", "sqlite://")
    setup = re.findall(r"```python\n(.*?)```", _usage(), re.S)[:2]
    code = _code((DOCS / page).read_text(encoding="utf-8"))
    assert any(line.startswith("assert ") for line in code)
    namespace = {"Decimal": Decimal}
    exec(  # pylint: disable=exec-used
        compile("\n".join(setup + code), str(DOCS / page), "exec"), namespace
    )
