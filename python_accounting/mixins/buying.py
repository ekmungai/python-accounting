# mixins/buying.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Provides functionality to Transactions that can purchase goods and services for an Entity.

"""

from functools import cached_property
from python_accounting.mixins.trading import TradingMixin


# pylint: disable=too-few-public-methods
class BuyingMixin(TradingMixin):
    """
    This class provides validation for Transaction that buy goods and services for an Entity.
    """

    # The rules are not set in __init__, which is not called for a Transaction loaded from
    # the database. They are not class attributes because the models import this module.

    main_account_types: list
    """
    (`list` of `Account.AccountType`): A list of Account
    Types that are allowed as main accounts for buying Transactions.
    """

    @cached_property
    def line_item_types(self) -> list:
        """
        (`list` of `Account.AccountType`): A list of Account
        Types that are allowed as Line Item accounts for buying Transactions.
        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Account,
        )

        return Account.purchasables

    @cached_property
    def account_type_map(self) -> dict:
        """
        (`dict` of `Account.AccountType`): A mapping of
        Transactions to the Account Types that apply to their validation.
        """
        from python_accounting.models import (  # pylint: disable=import-outside-toplevel
            Account,
        )

        return {
            "SupplierBill": Account.AccountType.PAYABLE,
            "DebitNote": Account.AccountType.PAYABLE,
            "CashPurchase": Account.AccountType.BANK,
        }
