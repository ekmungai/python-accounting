# tests/test_double_posting.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""A Transaction is posted to the Ledger once."""

from decimal import Decimal

import pytest
from sqlalchemy import event, func, select

from python_accounting.database.session import get_session
from python_accounting.exceptions import PostedTransactionError
from python_accounting.models import Ledger, Transaction
from python_accounting.transactions import CashSale
from python_accounting.utils.ledger_verification import verify_ledger


@pytest.fixture
def sale(tax_document):
    """An unposted cash sale of 100."""
    return tax_document(CashSale, [("100", "1", False, None, None)])[0]


def _ledgers(session) -> int:
    return session.scalar(
        select(func.count(Ledger.id))  # pylint: disable=not-callable
    )


@pytest.mark.parametrize("commit", [True, False])
@pytest.mark.parametrize("loaded", [True, False])
def test_posting_twice_is_refused(session, sale, commit, loaded):
    """The second posting fails, committed or not, and leaves the Ledger as it was."""
    if loaded:
        # The empty Ledgers are now cached on the Transaction.
        assert not sale.is_posted
    sale.post(session)
    if commit:
        session.commit()

    with pytest.raises(PostedTransactionError) as error:
        sale.post(session)
    assert str(error.value) == "A Transaction can only be posted once."
    session.commit()

    assert _ledgers(session) == 2
    assert sale.account.closing_balance(session) == Decimal(100)
    assert not verify_ledger(session)


def test_posting_twice_from_another_session_is_refused(engine, session, sale):
    """A session that loaded the Transaction before it was posted can't post it again."""
    session.commit()
    sale_id = sale.id
    with get_session(engine) as other:
        other.entity = other.get(type(sale.entity), sale.entity_id)
        stale = other.get(Transaction, sale_id)
        assert not stale.is_posted
        other.commit()
        stale.line_items  # pylint: disable=pointless-statement
        other.commit()

        sale.post(session)
        session.commit()

        with pytest.raises(PostedTransactionError):
            stale.post(other)


def test_posting_locks_the_transaction_before_checking(engine, session, sale):
    """The Transaction's row is locked before its Ledgers are looked for."""
    session.commit()
    executed = []
    event.listen(
        engine, "before_cursor_execute", lambda *args: executed.append(args[2])
    )
    sale.post(session)

    lock = next(i for i, sql in enumerate(executed) if sql.startswith("UPDATE"))
    check = next(
        i for i, sql in enumerate(executed) if "FROM" in sql and "ledger" in sql
    )
    assert "transaction" in executed[lock].split("SET", maxsplit=1)[0]
    assert lock < check
