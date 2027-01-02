# transactions/contra_entry.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents a Contra Entry Transaction.

"""
from typing import Any
from python_accounting.models import Account, Transaction
from python_accounting.mixins.trading import TradingMixin


class ContraEntry(TradingMixin, Transaction):  # pylint: disable=too-many-ancestors
    """Class for the Contra Entry Transaction."""

    __tablename__ = None
    __mapper_args__ = {
        "polymorphic_identity": Transaction.TransactionType.CONTRA_ENTRY,
    }

    line_item_types = [Account.AccountType.BANK]
    main_account_types = [Account.AccountType.BANK]
    main_account_credited = False
    account_type_map = {"ContraEntry": Account.AccountType.BANK}
    no_tax = True

    def __init__(self, **kw: Any) -> None:
        self.credited = self.main_account_credited
        self.transaction_type = Transaction.TransactionType.CONTRA_ENTRY
        super().__init__(**kw)
