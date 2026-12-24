# utils/schema_upgrade.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Brings the tables of an earlier version up to those of the installed one.

`create_all` creates missing tables but never alters one that exists, so a database
created by an earlier version lacks the columns added since. `find` compares the
database with the models and lists what is missing with the SQL that adds it, and
`upgrade` runs that SQL. Neither removes or renames anything, and tables and columns the
library does not know are left alone.

It works on databases created by version 2.0.0 or later.

"""
from dataclasses import dataclass

from sqlalchemy import DateTime, Numeric, UniqueConstraint, inspect, select, text
from sqlalchemy.dialects.postgresql import CreateEnumType
from sqlalchemy.schema import AddConstraint, CreateIndex, CreateTable

from python_accounting.models import Base, Ledger
from python_accounting.utils.ledger_verification import backfill_previous_hash_id

# What the existing rows get in a column that cannot be empty and has no default: they were
# recorded before there were exchange rates, at a rate of 1.
_FILLS = {
    ("balance", "exchange_rate"): "1",
    ("balance", "local_amount"): "amount",
    ("ledger", "local_amount"): "amount",
}


@dataclass
class SchemaChange:
    """A difference between the database and the models."""

    description: str
    """(str): What is missing or different."""
    statements: list
    """(list): The SQL statements that make the change, in the database's own dialect."""


class _Comparison:  # pylint: disable=too-few-public-methods
    """Compares the tables of one database with the models."""

    def __init__(self, connection) -> None:
        self.dialect = connection.dialect
        self.inspector = inspect(connection)
        self.schema = Base.metadata.schema
        self.names = set(self.inspector.get_table_names(schema=self.schema))
        self.ddl = self.dialect.ddl_compiler(self.dialect, None)

    def _is(self, *names) -> bool:
        return self.dialect.name in names

    def _sql(self, element) -> str:
        return str(element.compile(dialect=self.dialect)).strip()

    def _alter(self, table, clause) -> str:
        name = self.dialect.identifier_preparer.format_table(table)
        return f"ALTER TABLE {name} {clause}"

    def _quoted(self, column) -> str:
        return self.dialect.identifier_preparer.quote(column.name)

    def _specification(self, column) -> str:
        return self.ddl.get_column_specification(column)

    def changes(self) -> list:
        """The changes, new tables first as new columns may refer to them."""
        tables = Base.metadata.sorted_tables
        if not any(table.name in self.names for table in tables):
            raise ValueError(
                "The database has none of the library's tables. Create them with "
                "`Base.metadata.create_all`."
            )
        found = []
        for table in tables:
            if table.name not in self.names:
                found.append(self._new_table(table))
        for table in tables:
            if table.name in self.names:
                found.extend(self._new_columns(table))
                found.extend(self._new_indexes(table))
        return found

    def _new_table(self, table) -> SchemaChange:
        statements = []
        if self._is("postgresql"):
            existing = {enum["name"] for enum in self.inspector.get_enums(self.schema)}
            types = {
                column.type.name: column.type.dialect_impl(self.dialect)
                for column in table.columns
                if getattr(column.type, "enums", None)
            }
            statements += [
                self._sql(CreateEnumType(kind))
                for name, kind in types.items()
                if name not in existing
            ]
        statements.append(self._sql(CreateTable(table)))
        if not self._is("sqlite"):  # which has them in the table
            statements += [
                self._sql(AddConstraint(key, isolate_from_table=False))
                for key in table.foreign_key_constraints
                if key.use_alter
            ]
        statements += [self._sql(CreateIndex(index)) for index in table.indexes]
        return SchemaChange(f"New table {table.name}", statements)

    def _new_columns(self, table):
        existing = {
            column["name"]: column
            for column in self.inspector.get_columns(table.name, schema=self.schema)
        }
        for column in table.columns:
            if column.name not in existing:
                yield SchemaChange(
                    f"New column {table.name}.{column.name}",
                    self._add(table, column),
                )
                continue
            stored = existing[column.name]
            if stored["nullable"] and (table.name, column.name) in _FILLS:
                # Left behind by an upgrade that stopped halfway.
                yield SchemaChange(
                    f"Empty values in {table.name}.{column.name}",
                    self._fill(table, column),
                )
            elif self._outdated(column, stored) and not self._is("sqlite"):
                yield SchemaChange(
                    f"Type or default of {table.name}.{column.name}",
                    self._modify(table, column),
                )

    def _add(self, table, column) -> list:
        kind = self.dialect.type_compiler_instance.process(
            column.type, type_expression=column
        )
        name = self._quoted(column)
        fill = _FILLS.get((table.name, column.name))
        keys = [key.constraint for key in column.foreign_keys]
        unique = [
            constraint
            for constraint in table.constraints
            if isinstance(constraint, UniqueConstraint)
            and list(constraint.columns) == [column]
        ]
        if self._is("sqlite"):
            # It cannot add a constraint, or NOT NULL without a default, to a table.
            clause = f"ADD COLUMN {self._specification(column)}"
            if fill:
                clause += " DEFAULT 0"
            for key in column.foreign_keys:
                target = self.dialect.identifier_preparer.format_table(key.column.table)
                clause += f" REFERENCES {target} ({self._quoted(key.column)})"
            statements = [self._alter(table, clause)]
            if fill:
                statements.append(self._update(table, column, fill))
            if unique:
                statements.append(
                    f"CREATE UNIQUE INDEX uq_{table.name}_{column.name} ON "
                    f"{self.dialect.identifier_preparer.format_table(table)} ({name})"
                )
            return statements
        if fill:
            return [
                self._alter(table, f"ADD COLUMN {name} {kind}"),
                *self._fill(table, column),
            ]
        return [
            self._alter(table, f"ADD COLUMN {self._specification(column)}"),
            *(
                self._sql(AddConstraint(constraint, isolate_from_table=False))
                for constraint in keys + unique
            ),
        ]

    def _update(self, table, column, value, where="") -> str:
        name = self.dialect.identifier_preparer.format_table(table)
        return f"UPDATE {name} SET {self._quoted(column)} = {value}{where}"

    def _fill(self, table, column) -> list:
        name = self._quoted(column)
        return [
            self._update(
                table,
                column,
                _FILLS[table.name, column.name],
                f" WHERE {name} IS NULL",
            ),
            (
                self._alter(table, f"MODIFY {self._specification(column)}")
                if self._is("mysql", "mariadb")
                else self._alter(table, f"ALTER COLUMN {name} SET NOT NULL")
            ),
        ]

    def _narrower(self, column, stored) -> bool:
        """Whether the stored column holds fewer digits. A wider one is left as it is."""
        return isinstance(column.type, Numeric) and (
            (stored["type"].precision or column.type.precision) < column.type.precision
        )

    def _outdated(self, column, stored) -> bool:
        if self._narrower(column, stored):
            return True
        if column.server_default is not None and stored["default"] is None:
            return True
        # MySQL's DATETIME without a precision rounds to the second.
        return (
            self._is("mysql", "mariadb")
            and isinstance(column.type.dialect_impl(self.dialect), DateTime)
            and getattr(stored["type"], "fsp", None) is None
        )

    def _modify(self, table, column) -> list:
        if self._is("mysql", "mariadb"):
            return [self._alter(table, f"MODIFY {self._specification(column)}")]
        name = self._quoted(column)
        default = self.ddl.get_column_default_string(column)
        kind = self.dialect.type_compiler_instance.process(
            column.type, type_expression=column
        )
        statements = [self._alter(table, f"ALTER COLUMN {name} TYPE {kind}")]
        if default is not None:
            statements.append(
                self._alter(table, f"ALTER COLUMN {name} SET DEFAULT {default}")
            )
        return statements

    def _new_indexes(self, table):
        existing = [
            index["column_names"]
            for index in self.inspector.get_indexes(table.name, schema=self.schema)
        ]
        for index in table.indexes:
            if [column.name for column in index.columns] not in existing:
                yield SchemaChange(
                    f"New index {index.name}", [self._sql(CreateIndex(index))]
                )


def find(session) -> list:
    """
    List what the database lacks compared with the installed version. Changes nothing.

    Args:
        session (Session): The accounting session.

    Raises:
        ValueError: If the database has none of the library's tables.

    Returns:
        list: A SchemaChange for each difference, in the order to apply them.
    """
    return _Comparison(session.connection()).changes()


def upgrade(session) -> list:
    """
    Add what the database lacks (see `find`), and fill the new columns of existing rows.

    Back up the database first, and run it while nothing else uses the tables. It does not
    commit: on PostgreSQL the changes are undone if the session is rolled back. MySQL and
    MariaDB commit each change to a table by themselves, and SQLite keeps some of them
    after a rollback; if the upgrade stops halfway there, or is rolled back, run it again
    for the rest.

    No Ledger hash changes. Existing amounts are taken to be in the Entity's reporting
    Currency, as there were no exchange rates before.

    Args:
        session (Session): The accounting session.

    Raises:
        ValueError: If the database has none of the library's tables.

    Returns:
        list: The changes that were made.
    """
    connection = session.connection()
    changes = find(session)
    for change in changes:
        for statement in change.statements:
            # As text, a colon would mark a parameter.
            connection.execute(text(statement.replace(":", "\\:")))
    # Whether or not anything changed: an earlier upgrade may have stopped, or been rolled
    # back, after MySQL had committed the new column.
    if _links_missing(connection):
        backfill_previous_hash_id(session)
    return changes


def _links_missing(connection) -> bool:
    """Whether a Ledger that is not the first of its Entity lacks the link to the one before."""
    ledger, earlier = Ledger.__table__, Ledger.__table__.alias()
    return (
        connection.execute(
            select(ledger.c.id)
            .where(ledger.c.previous_hash_id.is_(None))
            .where(
                select(earlier.c.id)
                .where(earlier.c.entity_id == ledger.c.entity_id)
                .where(earlier.c.id < ledger.c.id)
                .exists()
            )
            .limit(1)
        ).first()
        is not None
    )
