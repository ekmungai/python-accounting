# transactions/client_receipt.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents a Client Receipt Transaction.

"""

from typing import Any
from python_accounting.models import Account, Transaction
from python_accounting.mixins import AssigningMixin
from python_accounting.mixins.trading import TradingMixin


class ClientReceipt(  # pylint: disable=too-many-ancestors
    TradingMixin, AssigningMixin, Transaction
):
    """Class for the Client Receipt Transaction."""

    __tablename__ = None
    __mapper_args__ = {
        "polymorphic_identity": Transaction.TransactionType.CLIENT_RECEIPT,
    }

    line_item_types = [Account.AccountType.BANK]
    main_account_types = [Account.AccountType.RECEIVABLE]
    main_account_credited = True
    account_type_map = {"ClientReceipt": Account.AccountType.RECEIVABLE}

    def __init__(self, **kw: Any) -> None:
        self.credited = self.main_account_credited
        self.transaction_type = Transaction.TransactionType.CLIENT_RECEIPT
        super().__init__(**kw)
