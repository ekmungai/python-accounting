# tests/test_docs_foreign_currency.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Runs the foreign currency example in the docs and checks its figures (#66).

The example's Python blocks run in order, with the session, entity and
currency the README's Usage section creates. Each ``print(...) # value``
line must print that value, so the figures the page shows stay true.
"""
import re
from decimal import Decimal
from pathlib import Path

PAGE = Path(__file__).resolve().parent.parent / "docs" / "foreign_currency.md"
PRINT = re.compile(r"^print\((?P<expression>.*)\) # (?P<value>\S+)$")


def _script() -> str:
    """The page's Python blocks, each printed figure turned into an assertion."""
    blocks = re.findall(r"```python\n(.*?)```", PAGE.read_text(encoding="utf-8"), re.S)
    lines = []
    for line in "".join(blocks).splitlines():
        match = PRINT.match(line)
        if match:
            line = (
                f"assert Decimal(str({match['expression']})) == "
                f"Decimal({match['value']!r}), {line!r}"
            )
        lines.append(line)
    return "\n".join(lines)


def test_example_figures(session, entity, currency):
    """Every figure printed on the page is the one the library gives."""
    script = _script()
    assert script.count("assert ") == 16
    exec(  # pylint: disable=exec-used
        compile(script, str(PAGE), "exec"),
        {"session": session, "entity": entity, "currency": currency, "Decimal": Decimal},
    )
