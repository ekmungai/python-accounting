# tests/schema_2_1_0.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""The tables as version 2.1.0 created them (2.0.0 as well), for the upgrade tests.

A record of a released version: do not change it with the models.
"""

from sqlalchemy import (
    DECIMAL,
    Boolean,
    Column,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
)
from sqlalchemy.dialects import mysql

TIMESTAMP = DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")

ACCOUNT_TYPES = (
    "NON_CURRENT_ASSET",
    "CONTRA_ASSET",
    "INVENTORY",
    "BANK",
    "CURRENT_ASSET",
    "RECEIVABLE",
    "NON_CURRENT_LIABILITY",
    "CONTROL",
    "CURRENT_LIABILITY",
    "PAYABLE",
    "RECONCILIATION",
    "EQUITY",
    "OPERATING_REVENUE",
    "OPERATING_EXPENSE",
    "NON_OPERATING_REVENUE",
    "DIRECT_EXPENSE",
    "OVERHEAD_EXPENSE",
    "OTHER_EXPENSE",
)

metadata = MetaData(
    naming_convention={
        # Not the names 2.1.0 gave them, which were the database's own, but the tests need
        # some to drop the tables by.
        "fk": "old_%(table_name)s_%(column_0_name)s",
    }
)

Table(
    "recyclable",
    metadata,
    Column("deleted_at", TIMESTAMP),
    Column("destroyed_at", TIMESTAMP),
    Column("recycled_type", String(255), nullable=False),
    Column("id", Integer, primary_key=True),
    Column("created_at", TIMESTAMP, nullable=False),
    Column("updated_at", TIMESTAMP, nullable=False),
)
Table(
    "user",
    metadata,
    Column("name", String(255), nullable=False),
    Column("email", String(255), nullable=False),
    Column("entity_id", Integer, ForeignKey("entity.id", use_alter=True), nullable=False),
    Column("id", Integer, primary_key=True),
    Column("created_at", TIMESTAMP, nullable=False),
    Column("updated_at", TIMESTAMP, nullable=False),
)
Table(
    "category",
    metadata,
    Column("id", Integer, ForeignKey("recyclable.id"), primary_key=True),
    Column("name", String(255), nullable=False),
    Column("category_account_type", Enum(*ACCOUNT_TYPES, name="accounttype"), nullable=False),
    Column("entity_id", Integer, ForeignKey("entity.id", use_alter=True), nullable=False),
)
Table(
    "currency",
    metadata,
    Column("id", Integer, ForeignKey("recyclable.id"), primary_key=True),
    Column("name", String(255), nullable=False),
    Column("code", String(3), nullable=False),
    Column("entity_id", Integer, ForeignKey("entity.id", use_alter=True), nullable=False),
)
Table(
    "recycled",
    metadata,
    Column("recycled_id", Integer, ForeignKey("recyclable.id"), nullable=False),
    Column("restored_at", TIMESTAMP),
    Column("entity_id", Integer, ForeignKey("entity.id", use_alter=True), nullable=False),
    Column("id", Integer, primary_key=True),
    Column("created_at", TIMESTAMP, nullable=False),
    Column("updated_at", TIMESTAMP, nullable=False),
)
Table(
    "reporting_period",
    metadata,
    Column("id", Integer, ForeignKey("recyclable.id"), primary_key=True),
    Column("calendar_year", Integer, nullable=False),
    Column("period_count", Integer, nullable=False),
    Column("status", Enum("OPEN", "ADJUSTING", "CLOSED", name="status"), nullable=False),
    Column("entity_id", Integer, ForeignKey("entity.id", use_alter=True), nullable=False),
    UniqueConstraint("calendar_year", "entity_id"),
    UniqueConstraint("period_count", "entity_id"),
)
Table(
    "account",
    metadata,
    Column("id", Integer, ForeignKey("recyclable.id"), primary_key=True),
    Column("name", String(255), nullable=False),
    Column("description", String(1000)),
    Column("account_code", Integer, nullable=False),
    Column("account_type", Enum(*ACCOUNT_TYPES, name="accounttype"), nullable=False),
    Column("currency_id", Integer, ForeignKey("currency.id"), nullable=False),
    Column("category_id", Integer, ForeignKey("category.id")),
    Column("entity_id", Integer, ForeignKey("entity.id", use_alter=True), nullable=False),
)
Table(
    "entity",
    metadata,
    Column("id", Integer, ForeignKey("recyclable.id"), primary_key=True),
    Column("name", String(255), nullable=False),
    Column("multi_currency", Boolean, nullable=False),
    Column("mid_year_balances", Boolean, nullable=False),
    Column("year_start", Integer, nullable=False),
    Column("locale", String(5), nullable=False),
    Column("currency_id", Integer, ForeignKey("currency.id")),
    Column("reporting_period_id", Integer, ForeignKey("reporting_period.id")),
)
Table(
    "balance",
    metadata,
    Column("id", Integer, ForeignKey("recyclable.id"), primary_key=True),
    Column("transaction_date", TIMESTAMP, nullable=False),
    Column("reference", String(255)),
    Column("transaction_no", String(255), nullable=False),
    Column(
        "transaction_type",
        Enum("CLIENT_INVOICE", "SUPPLIER_BILL", "JOURNAL_ENTRY", name="balancetransactions"),
        nullable=False,
    ),
    Column("amount", DECIMAL(13, 4), nullable=False),
    Column("balance_type", Enum("DEBIT", "CREDIT", name="balancetype"), nullable=False),
    Column("currency_id", Integer, ForeignKey("currency.id"), nullable=False),
    Column("account_id", Integer, ForeignKey("account.id"), nullable=False),
    Column("reporting_period_id", Integer, ForeignKey("reporting_period.id"), nullable=False),
    Column("entity_id", Integer, ForeignKey("entity.id", use_alter=True), nullable=False),
)
Table(
    "tax",
    metadata,
    Column("id", Integer, ForeignKey("recyclable.id"), primary_key=True),
    Column("name", String(255), nullable=False),
    Column("code", String(5), nullable=False),
    Column("rate", DECIMAL(13, 4), nullable=False),
    Column("account_id", Integer, ForeignKey("account.id")),
    Column("entity_id", Integer, ForeignKey("entity.id", use_alter=True), nullable=False),
)
Table(
    "transaction",
    metadata,
    Column("id", Integer, ForeignKey("recyclable.id"), primary_key=True),
    Column("transaction_date", TIMESTAMP, nullable=False),
    Column("transaction_no", String(255)),
    Column(
        "transaction_type",
        Enum(
            "CASH_SALE",
            "CLIENT_INVOICE",
            "CREDIT_NOTE",
            "CLIENT_RECEIPT",
            "CASH_PURCHASE",
            "SUPPLIER_BILL",
            "DEBIT_NOTE",
            "SUPPLIER_PAYMENT",
            "CONTRA_ENTRY",
            "JOURNAL_ENTRY",
            name="transactiontype",
        ),
        nullable=False,
    ),
    Column("narration", String(1000), nullable=False),
    Column("reference", String(255)),
    Column("main_account_amount", DECIMAL(13, 4), nullable=False),
    Column("credited", Boolean, nullable=False),
    Column("compound", Boolean, nullable=False),
    Column("currency_id", Integer, ForeignKey("currency.id"), nullable=False),
    Column("account_id", Integer, ForeignKey("account.id"), nullable=False),
    Column("entity_id", Integer, ForeignKey("entity.id", use_alter=True), nullable=False),
    UniqueConstraint("transaction_no", "entity_id"),
)
Table(
    "assignment",
    metadata,
    Column("assignment_date", TIMESTAMP, nullable=False),
    Column("transaction_id", Integer, ForeignKey("transaction.id")),
    Column("assigned_id", Integer, nullable=False),
    Column("assigned_type", String(255), nullable=False),
    Column("assigned_no", String(255), nullable=False),
    Column("amount", DECIMAL(13, 4), nullable=False),
    Column("entity_id", Integer, ForeignKey("entity.id", use_alter=True), nullable=False),
    Column("id", Integer, primary_key=True),
    Column("created_at", TIMESTAMP, nullable=False),
    Column("updated_at", TIMESTAMP, nullable=False),
)
Table(
    "line_item",
    metadata,
    Column("id", Integer, ForeignKey("recyclable.id"), primary_key=True),
    Column("narration", String(1000), nullable=False),
    Column("quantity", DECIMAL(13, 4), nullable=False),
    Column("amount", DECIMAL(13, 4), nullable=False),
    Column("credited", Boolean, nullable=False),
    Column("tax_inclusive", Boolean, nullable=False),
    Column("account_id", Integer, ForeignKey("account.id"), nullable=False),
    Column("transaction_id", Integer, ForeignKey("transaction.id")),
    Column("tax_id", Integer, ForeignKey("tax.id")),
    Column("entity_id", Integer, ForeignKey("entity.id", use_alter=True), nullable=False),
)
Table(
    "ledger",
    metadata,
    Column("id", Integer, ForeignKey("recyclable.id"), primary_key=True),
    Column("transaction_date", TIMESTAMP, nullable=False),
    Column("entry_type", Enum("DEBIT", "CREDIT", name="balancetype"), nullable=False),
    Column("amount", DECIMAL(13, 4), nullable=False),
    Column("hash", String(500)),
    Column(
        "transaction_id",
        Integer,
        ForeignKey("transaction.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column(
        "currency_id",
        Integer,
        ForeignKey("currency.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column(
        "post_account_id",
        Integer,
        ForeignKey("account.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column(
        "folio_account_id",
        Integer,
        ForeignKey("account.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("line_item_id", Integer, ForeignKey("line_item.id", ondelete="RESTRICT")),
    Column("tax_id", Integer, ForeignKey("tax.id", ondelete="RESTRICT")),
    Column("entity_id", Integer, ForeignKey("entity.id", use_alter=True), nullable=False),
)
