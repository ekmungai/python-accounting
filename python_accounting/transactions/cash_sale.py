# transactions/cash_sale.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents a Cash Sale Transaction.

"""
from typing import Any
from python_accounting.models import Account, Transaction
from python_accounting.mixins import SellingMixin


class CashSale(SellingMixin, Transaction):  # pylint: disable=too-many-ancestors
    """Class for the Cash Sale Transaction."""

    __tablename__ = None
    __mapper_args__ = {
        "polymorphic_identity": Transaction.TransactionType.CASH_SALE,
    }

    main_account_types = [Account.AccountType.BANK]
    main_account_credited = False

    def __init__(self, **kw: Any) -> None:
        self.credited = self.main_account_credited
        self.transaction_type = Transaction.TransactionType.CASH_SALE
        super().__init__(**kw)
