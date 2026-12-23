# tests/test_schema_upgrade.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Bringing the tables of an earlier version up to the installed one's."""

from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import Numeric, func, inspect, select, text, update
from sqlalchemy.schema import DropConstraint, ForeignKeyConstraint, MetaData, Table

from python_accounting.database.session import get_session
from python_accounting.models import Account, Balance, Base, Entity, Ledger
from python_accounting.reports import BalanceSheet
from python_accounting.transactions import CashSale, ClientInvoice
from python_accounting.utils.ledger_verification import verify_ledger, verify_transactions
from python_accounting.utils.schema_upgrade import find, upgrade
from tests.schema_2_1_0 import metadata as old_metadata


def _drop_everything(engine):
    """Whatever the tables' constraints are called."""
    with engine.begin() as connection:
        if engine.dialect.name == "sqlite":
            # SQLite connections enforce foreign keys since
            # get_session switched the pragma on, and the Entity and
            # Currency tables refer to each other, so no drop order
            # works. The other dialects drop the constraints below.
            connection.execute(text("PRAGMA foreign_keys=OFF"))
        inspector = inspect(connection)
        names = [name for name in Base.metadata.tables if inspector.has_table(name)]
        if engine.dialect.name != "sqlite":
            for name in names:
                table = Table(name, MetaData())
                for key in inspector.get_foreign_keys(name):
                    constraint = ForeignKeyConstraint([], [], name=key["name"])
                    constraint.parent = table
                    connection.execute(DropConstraint(constraint))
        quote = engine.dialect.identifier_preparer.quote
        for name in names:
            connection.execute(text(f"DROP TABLE {quote(name)}"))
        if engine.dialect.name == "postgresql":
            for enum in inspect(connection).get_enums():
                connection.execute(text(f"DROP TYPE {enum['name']}"))


@pytest.fixture
def old_database(engine, session, entity, currency, post_document):
    """A database as version 2.1.0 left it, with a sale, an invoice and a Balance."""
    kinds = Account.AccountType
    bank, client, sales, capital = (
        Account(name=kind.value, account_type=kind, currency_id=currency.id, entity_id=entity.id)
        for kind in (kinds.BANK, kinds.RECEIVABLE, kinds.OPERATING_REVENUE, kinds.EQUITY)
    )
    session.add_all([bank, client, sales, capital])
    session.commit()
    post_document(CashSale, bank, sales, datetime.now(), "100")
    post_document(ClientInvoice, client, sales, datetime.now(), "30")
    for account, kind in (
        (bank, Balance.BalanceType.DEBIT),
        (capital, Balance.BalanceType.CREDIT),
    ):
        session.add(
            Balance(
                transaction_date=datetime(datetime.now().year - 1, 6, 1),
                transaction_type=Balance.BalanceTransactions.JOURNAL_ENTRY,
                amount=Decimal(500),
                balance_type=kind,
                account_id=account.id,
                entity_id=entity.id,
            )
        )
    session.commit()
    entity_id = entity.id

    with engine.begin() as connection:
        rows = {
            table.name: connection.execute(
                select(*(Base.metadata.tables[table.name].c[column.name] for column in table.c))
            )
            .mappings()
            .all()
            for table in old_metadata.sorted_tables
        }
    session.close()
    _drop_everything(engine)
    old_metadata.create_all(engine)
    tables = old_metadata.tables
    with engine.begin() as connection:
        # Its currency and Reporting Period refer back to the Entity.
        (row,) = rows.pop("entity")
        links = {"currency_id": None, "reporting_period_id": None}
        connection.execute(tables["recyclable"].insert(), rows.pop("recyclable"))
        connection.execute(tables["entity"].insert(), {**row, **links})
        for name, values in rows.items():
            if values:
                connection.execute(
                    tables[name].insert(),
                    [
                        {key: getattr(value, "name", value) for key, value in item.items()}
                        for item in values
                    ],
                )
        connection.execute(update(tables["entity"]).values({key: row[key] for key in links}))
        if engine.dialect.name == "postgresql":
            # The ids were given, so the sequences are still at the start.
            for table in tables.values():
                if table.name == "recyclable" or "created_at" in table.c:
                    sequence = f"pg_get_serial_sequence('\"{table.name}\"', 'id')"
                    connection.execute(select(func.setval(text(sequence), 1000)))
    yield entity_id
    _drop_everything(engine)


def _columns(engine):
    """Each column's type, whether it may be empty, and whether it has a default."""
    inspector = inspect(engine)
    return {
        (table, column["name"]): (
            str(column["type"]),
            column["nullable"],
            # SQLite cannot add defaults to existing columns, and needs one for a new one.
            engine.dialect.name == "sqlite" or column["default"] is not None,
            [
                key["referred_table"]
                for key in inspector.get_foreign_keys(table)
                if key["constrained_columns"] == [column["name"]]
                # Once any test has created the tables for another database, SQLAlchemy
                # leaves the deferred keys out of the tables it creates for SQLite.
                and engine.dialect.name != "sqlite"
            ],
        )
        for table in Base.metadata.tables
        for column in inspector.get_columns(table)
    }


def _constraints(engine):
    """Each table's unique columns and indexes, and each column's choices and length."""
    inspector = inspect(engine)
    found = {}
    for table in Base.metadata.tables:
        indexes = inspector.get_indexes(table)
        # SQLite gets a unique index where the others get a constraint.
        found[table, "unique"] = sorted(
            [tuple(item["column_names"]) for item in inspector.get_unique_constraints(table)]
            + [tuple(index["column_names"]) for index in indexes if index.get("unique")]
        )
        found[table, "indexes"] = sorted(
            tuple(index["column_names"]) for index in indexes if not index.get("unique")
        )
        for column in inspector.get_columns(table):
            found[table, column["name"]] = (
                tuple(getattr(column["type"], "enums", None) or ()),
                getattr(column["type"], "length", None),
            )
    return found


def test_a_current_database_needs_nothing(session):
    """There is nothing to find or to change."""
    assert not find(session)
    assert not upgrade(session)


def test_find_changes_nothing(engine, old_database):
    """It lists what is missing, with the SQL."""
    assert old_database
    with get_session(engine) as session:
        changes = find(session)
        assert len(find(session)) == len(changes)
    descriptions = [change.description for change in changes]
    assert "New table exchange_rate" in descriptions
    assert "New column ledger.local_amount" in descriptions
    assert "New index ix_ledger_entity_id_id" in descriptions
    assert all(change.statements for change in changes)


def test_the_upgraded_tables_are_the_installed_ones(engine, old_database):
    """Every column is as `create_all` would have made it."""
    assert old_database
    with get_session(engine) as session:
        upgrade(session)
        session.commit()
        assert not find(session)
    upgraded, constraints = _columns(engine), _constraints(engine)
    _drop_everything(engine)
    Base.metadata.create_all(engine)
    installed = _columns(engine)
    # A change to the models that `find` does not look for, such as another choice for an
    # existing column, has to be added to it before this passes again.
    assert constraints == _constraints(engine)
    assert upgraded.keys() == installed.keys()
    for key, column in installed.items():
        if engine.dialect.name == "sqlite" and isinstance(
            Base.metadata.tables[key[0]].c[key[1]].type, Numeric
        ):
            continue  # it ignores the precision, which stays as it was
        assert upgraded[key] == column, key


def test_the_books_after_the_upgrade(engine, old_database):
    """The hashes verify, the reports balance and new Transactions can be posted."""
    with get_session(engine) as session:
        upgrade(session)
        session.commit()
        session.entity = session.get(Entity, old_database)
        assert not verify_ledger(session, old_database)
        assert not verify_transactions(session, old_database)
        assert (
            session.scalar(
                select(func.count(Ledger.id)).where(Ledger.local_amount != Ledger.amount)
            )
            == 0
        )
        assert {balance.local_amount for balance in session.scalars(select(Balance))} == {
            Decimal(500)
        }
        sheet = BalanceSheet(session)
        assert sheet.result_amounts["NET_ASSETS"] == Decimal(630)
        invoice = session.scalars(select(ClientInvoice)).one()
        invoice.reverse(session, datetime.now(), "Entered twice")
        session.commit()
        assert not verify_ledger(session, old_database)


def test_an_upgrade_that_stopped_halfway(engine, old_database):
    """Running it again does the rest: MySQL commits each change by itself."""
    assert old_database
    with get_session(engine) as session:
        changes = find(session)
        for change in changes[: len(changes) // 2]:
            session.execute(text(change.statements[0].replace(":", "\\:")))
        session.commit()
        upgrade(session)
        session.commit()
        assert not find(session)
        assert (
            session.scalar(
                select(func.count(Ledger.id))
                .where(Ledger.local_amount == Ledger.amount)
                .execution_options(ignore_isolation=True)
            )
            == 4
        )


def test_an_empty_database(engine, session):
    """There is nothing to upgrade, and `create_all` is the way to start."""
    _drop_everything(engine)
    with pytest.raises(ValueError, match="create_all"):
        find(session)


def test_an_upgrade_that_was_rolled_back(engine, old_database):
    """Running it again links the Ledgers, even where the columns were already committed."""
    assert old_database
    with get_session(engine) as session:
        upgrade(session)
        session.rollback()
    with get_session(engine) as session:
        upgrade(session)
        session.commit()
        assert not find(session)
        assert (
            session.scalar(
                select(func.count(Ledger.id))
                .where(Ledger.previous_hash_id.is_(None))
                .execution_options(ignore_isolation=True)
            )
            == 1
        )
