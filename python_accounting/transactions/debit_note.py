# transactions/debit_note.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents a Debit Note Transaction.

"""
from typing import Any
from python_accounting.models import Account, Transaction
from python_accounting.mixins import BuyingMixin, AssigningMixin


class DebitNote(  # pylint: disable=too-many-ancestors
    BuyingMixin, AssigningMixin, Transaction
):
    """Class for the Debit Note Transaction."""

    __tablename__ = None
    __mapper_args__ = {
        "polymorphic_identity": Transaction.TransactionType.DEBIT_NOTE,
    }

    main_account_types = [Account.AccountType.PAYABLE]
    main_account_credited = False

    def __init__(self, **kw: Any) -> None:
        self.credited = self.main_account_credited
        self.transaction_type = Transaction.TransactionType.DEBIT_NOTE
        super().__init__(**kw)
