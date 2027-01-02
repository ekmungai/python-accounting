# transactions/supplier_payment.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents a Supplier Payment Transaction.

"""
from typing import Any
from python_accounting.models import Account, Transaction
from python_accounting.mixins.trading import TradingMixin
from python_accounting.mixins import AssigningMixin


class SupplierPayment(
    # pylint: disable=too-many-ancestors
    TradingMixin,
    AssigningMixin,
    Transaction,
):
    """Class for the Supplier Payment Transaction."""

    __tablename__ = None
    __mapper_args__ = {
        "polymorphic_identity": Transaction.TransactionType.SUPPLIER_PAYMENT,
    }

    line_item_types = [Account.AccountType.BANK]
    main_account_types = [Account.AccountType.PAYABLE]
    main_account_credited = False
    account_type_map = {"SupplierPayment": Account.AccountType.PAYABLE}

    def __init__(self, **kw: Any) -> None:
        self.credited = self.main_account_credited
        self.transaction_type = Transaction.TransactionType.SUPPLIER_PAYMENT
        super().__init__(**kw)
