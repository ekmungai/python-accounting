# transactions/supplier_bill.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents a Supplier Bill Transaction.

"""
from typing import Any
from python_accounting.models import Account, Transaction
from python_accounting.mixins import BuyingMixin, ClearingMixin


class SupplierBill(  # pylint: disable=too-many-ancestors
    BuyingMixin, ClearingMixin, Transaction
):
    """Class for the Supplier Bill Transaction."""

    __tablename__ = None
    __mapper_args__ = {
        "polymorphic_identity": Transaction.TransactionType.SUPPLIER_BILL,
    }

    main_account_types = [Account.AccountType.PAYABLE]
    main_account_credited = True

    def __init__(self, **kw: Any) -> None:
        self.credited = self.main_account_credited
        self.transaction_type = Transaction.TransactionType.SUPPLIER_BILL
        super().__init__(**kw)
