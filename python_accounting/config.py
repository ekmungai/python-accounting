# config.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
This module provides the configuration for python accounting. Its properties are populated from 
`config.toml
<https://github.com/ekmungai/python-accounting/blob/main/python_accounting/config.toml>`__
by default and should be adequate for most settings, but there are a few methods for overriding the database, 
hashing and dates configurations. The library only reads the `config` object defined here, so 
more extensive custom configurations should change its attributes rather than create another
instance of the class.

Configure the `config` object before importing any models or reports. Most settings are read when
they are used, but the column types are fixed when the models are imported, so a later change to
`amount_precision` has no effect. Set the hashing settings before posting any Transactions, as
records verify only under the settings they were hashed with. ::

    from python_accounting.config import config

    config.configure_database("sqlite://")

    from python_accounting.models import Entity  # import models and reports after configuring

"""
import os
import pathlib
import tomllib


def _check_chain(chain) -> None:
    if chain not in ("legacy", "entity"):
        raise ValueError(f"Unknown hashing chain {chain!r}, use 'legacy' or 'entity'.")


class Config:
    """
    Python Accounting configuration class.
    """

    database: dict
    """
    The database configuration.
    ::
        {
            url (str): The database connection string. Defaults to 'sqlite://'.
            echo (bool): Whether to output the SqlAlchemy generated queries to the console.
            Defaults to false.
            include_deleted (bool): Whether to include soft deleted records in query results.
            Defaults to false. 
            ignore_isolation (bool): Whether to include records from all entities in query
            results. Bulk UPDATE and DELETE of a model through a session, such as
            `update(Account)`, are likewise confined to the session's Entity, but they also
            change that Entity's soft-deleted records, as the soft-delete filter does not
            apply to them. Statements on a table, such as `update(Account.__table__)`, are
            not filtered, as with queries. A bulk DELETE of a recyclable model leaves its
            `recyclable` row.
            Defaults to false.
            schema (str): The database schema of the library's tables, so that they do not
            clash with the application's own `user` or `transaction` table. Read when the
            models are imported. Not set by default. Not supported by SQLite.
        }
    """
    hashing: dict
    """
    Configuration for hashing Ledger records to guard against direct database tampering.
    ::
        {
            salt (str): The initial value for the ledger hashing. The default,
            'hashing salt', is a demonstration value: every deployment must
            set its own salt, generated rather than guessable.
            algorithm (str): The Algorithm to use for encoding the hashes. Defaults to 'sha256'.
            chain (str): How each Ledger record's hash takes in the one before it. 'legacy' (the
            default) uses the record whose id is one less, which can be another kind of record, so
            the chain has gaps. 'entity' uses the previous Ledger record of the same Entity, so
            changing a Ledger record fails its own verification, and changing its hash also fails
            the verification of the next Ledger record of the Entity. Each link is checked on its
            own, so check every Transaction to find a change. Records verify only under the setting
            they were hashed with, so choose it before posting the first Transaction and do not
            change it afterwards. With 'entity', posting locks the Entity's row until the session
            commits or rolls back, so sessions posting for the same Entity take turns. On MySQL
            and MariaDB the lock is taken before the first record of the Entity is inserted, so
            other sessions writing records of that Entity also wait. Under PostgreSQL's
            REPEATABLE READ or SERIALIZABLE, the session that waited fails with a serialization
            error instead, and must roll back and post again.
        }
    """
    dates: dict
    """
    Configuration for formatting dates in reports.
    ::
        {
            short (str): The format for short dates. Defaults to '%Y-%m-%d'.
            long (str): The format for long dates. Defaults to '%d, %b %Y'.
        }
    """
    accounts: dict
    """
    Account Types, Codes and Financial Report section membership Configuration
    ::
        {
            types (dict): The Account Types used by the report sections,
                which present the primary financial statements consistent
                with US GAAP (ASC 205, 210, 220, 230, 505) and IFRS
                (IAS 1, IAS 7); see docs/presentation_mapping.md:
            label (str): The human readable name of the Account Type.
            account_code (int): The starting point for the genaration of Account Codes for
            Accounts of the type.
            purchasables (list): Account types that can be used in purchasing Transations. 
            monetary (list): Account types holding monetary items, which are retranslated at
                the closing rate.
        }
    """
    transactions: dict
    """
    Transaction Types, Number Prefixes and clearable/assignable Configuration
    ::
        {
            types (`dict`): The Transaction Types used by the library to
                produce the primary financial statements in a presentation
                consistent with US GAAP (ASC 205, 210, 220, 230, 505) and
                IFRS (IAS 1, IAS 7); see docs/presentation_mapping.md
            label (`str`): The human readable name of the Transaction Type.
            transaction_no_prefix (`int`): The code to be inserted at the beginningof the
            Transaction's type's sequentially generated transaction number.
            clearables (`list`): Transaction types that can cleared by assignable Transactions.  
            assignables (`list`): Transaction types that can user to cleared (have assigned
            to them) clearable Transactions.
        }  
    """
    reports: dict
    """
    Configuration for Financial Reports.
    ::
        {
            indent_length (`int`): Number of spaces to indent report sections. Defaults to 4.
            result_length (`int`): Number of characters to underline report results. Defaults
            to 15.
            aging_schedule_brackets (`dict`): The labels and max age in days for aging schedule
            brackets.
        }  
    """

    def __init__(self, config_file) -> None:
        with open(config_file, "rb") as f:
            configuration = tomllib.load(f)
            for k, v in configuration.items():
                setattr(self, k, v)
        _check_chain(self.hashing.get("chain", "legacy"))

    def configure_database(
        self, url, echo=False, include_deleted=False, ignore_isolation=False
    ) -> None:
        # pylint: disable = line-too-long
        """
        Configures the database.

        Args:
            url (str): The database connection string.
            echo (bool): Whether to output the SqlAlchemy generated queries to the console. Defaults to false.
            include_deleted (bool): Whether to include soft deleted records in query results. Defaults to false.
            ignore_isolation (bool): Whether to include records from all entities in query results. Bulk UPDATE and DELETE of a model through a session, such as `update(Account)`, are likewise confined to the session's Entity, but they also change that Entity's soft-deleted records. Statements on a table, such as `update(Account.__table__)`, are not filtered. Defaults to false.
        """
        # pylint: enable = line-too-long
        self.database["url"] = url
        self.database["echo"] = echo
        self.database["include_deleted"] = include_deleted
        self.database["ignore_isolation"] = ignore_isolation

    def configure_hashing(
        self, salt="hashing salt", algorithm="sha256", chain="legacy"
    ) -> None:
        """
        Configures hashing.

        Args:
            salt (str): The initial value for the ledger hashing. The default is a
            demonstration value; every deployment must set its own.
            algorithm (str): The Algorithm to use for encoding the hashes. Defaults to 'sha256'.
            chain (str): 'legacy' or 'entity', see `hashing`. Defaults to 'legacy'.

        Raises:
            ValueError: If the chain is not 'legacy' or 'entity'.
        """
        _check_chain(chain)
        self.hashing["salt"] = salt
        self.hashing["algorithm"] = algorithm
        self.hashing["chain"] = chain

    def configure_dates(self, short="%Y-%m-%d", long="%d, %b %Y") -> None:
        """
        Configures dates.

        Args:
            short (str): The format for short dates. Defaults to '%Y-%m-%d'.
            long (str): The format for long dates. Defaults to '%d, %b %Y'.
        """
        self.dates["short"] = short
        self.dates["long"] = long


default_configuration = os.path.join(
    pathlib.Path(__file__).parent.resolve(), "config.toml"
)
config = Config(config_file=default_configuration)
"""The default configuration"""
