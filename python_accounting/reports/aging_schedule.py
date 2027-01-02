# reports/aging_schedule.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents amounts oustanding to/from suppliers/clients, grouped by their age.

"""

import json
from datetime import datetime
from python_accounting.models import Account
from python_accounting.config import config
from python_accounting.reports.financial_statement import (
    amount_text,
    refuse_mixed_currencies,
    report_header,
)
from python_accounting.utils.dates import get_dates
from python_accounting.utils.rounding import money_quantize


# pylint: disable=too-few-public-methods
class AgingSchedule:
    """This class displays the outstanding balances for recievables and payables categorised by how long they have been outstanding."""  # pylint: disable=line-too-long

    brackets = config.reports["aging_schedule_brackets"]
    """
    (dict): Categories of ages in days and their labels.
    ::
        {
            current (int): Days in the current bracket. Defaults to 30.
            31 - 90 days (int): Days in the quarter bracket. Defaults to 90.
            91 - 180 days (int): Days in the half year bracket. Defaults to 180.
            181 - 270 days (int): Days in the three quarters bracket. Defaults to 270.
            271 - 365 days (int): Days in the whole year bracket. Defaults to 365.
            365+ (bad debts) (int): Days in the year plus bracket. Defaults to 1000000000 (infinity).
        }
    
    """
    balances: dict
    """
    (dict): The total outstanding amounts per age bracket.
    ::
        {
            current (Decimal): Balances outstanding for up to 30 days.
            31 - 90 days (Decimal): Balances outstanding for up to 90 days.
            91 - 180 days (Decimal): Balances outstanding for up to 180 days.
            181 - 270 days (Decimal): Balances outstanding for up to 270 days.
            271 - 365 days (Decimal): Balances outstanding for up to 365 days.
            365+ (bad debts) (Decimal): Balances over a year old.
        }
    """
    accounts: list
    """(list): The Account who's outsanding transactions constitue the balances."""
    account_type = None
    """
    (`Account.AccountType.RECEIVABLE|Account.AccountType.PAYABLE`):
    The Account type to get aged balances for. Can only be Receivable or Payable.
    """
    end_date: datetime
    """(datetime): The latest transaction date for Transaction amounts to be included
    in the balances."""

    def __init__(
        self,
        session,
        account_type: Account.AccountType,
        end_date: datetime = None,
    ) -> None:
        self.account_type = account_type
        self.accounts = []
        self.balances = {k: 0 for k, v in self.brackets.items()}
        _, self.end_date, _, _ = get_dates(session, None, end_date)
        currencies = self.currencies = set()
        self.session = session
        # Kept apart from the Accounts, whose attributes the next schedule replaces.
        self._account_balances = []

        for account in (
            session.query(Account)
            .filter(Account.account_type == account_type)
            .filter(Account.entity_id == session.entity.id)
            .all()
        ):
            # Added up before the next Account's schedule is made: a Journal Entry can be
            # in both, and carries the outstanding amount of the last one it was listed in.
            transactions = account.statement(session, None, self.end_date, True)[
                "transactions"
            ]
            if transactions:
                # #66: the brackets add outstanding amounts in the
                # reporting currency, when the Entity has one.
                currencies.add(account.balance_currency_code(local=True))
                account.balances = {k: 0 for k, v in self.brackets.items()}
                self._allocate_balances(transactions, account)
                self.accounts.append(account)
                self._account_balances.append((account, account.balances))
        # M10: the schedule adds up the outstanding amounts of the accounts it
        # reports, so it refuses when they are in more than one currency.
        refuse_mixed_currencies(currencies)

    def to_dict(self) -> dict:
        """
        The schedule as plain data, ready for `json.dumps`. Amounts are strings, so no digit
        is lost to a float. The totals are in the reporting currency if the Entity has one,
        and each Account's amounts in its own.

        Returns:
            dict: The account type, Entity, currency, end date, and the outstanding amounts by
            age bracket, in total under `balances` and for each of the `accounts`.
        """
        return {
            "report": "aging_schedule",
            "account_type": self.account_type.value,
            **report_header(self.session, self.currencies),
            "end_date": self.end_date.date().isoformat(),
            "balances": {
                bracket: amount_text(self.session, self.currencies, amount)
                for bracket, amount in self.balances.items()
            },
            "accounts": [
                {
                    "id": account.id,
                    "code": account.account_code,
                    "name": account.name,
                    "currency": account.currency.code,
                    "balances": {
                        bracket: f"{money_quantize(amount, account.currency.decimal_places):f}"
                        for bracket, amount in balances.items()
                    },
                }
                for account, balances in self._account_balances
            ],
        }

    def to_json(self, **kwargs) -> str:
        """
        The schedule as JSON (see `to_dict`).

        Args:
            **kwargs: Passed on to `json.dumps`, e.g. `indent=2`.

        Returns:
            str: The JSON document.
        """
        return json.dumps(self.to_dict(), **kwargs)

    def __repr__(self) -> str:
        return f"{self.account_type} Aging Schedule as at {str(self.end_date)}"

    def _allocate_balances(self, transactions: list, account: Account) -> None:
        for transaction in transactions:
            bracket = [
                bracket
                for bracket, max_age in self.brackets.items()
                if transaction.age <= max_age
            ][0]
            # #66: in the reporting currency, so accounts in different
            # currencies can be added together. The account's own
            # brackets stay in its currency.
            self.balances[bracket] += transaction.local_uncleared_amount
            account.balances[bracket] += transaction.uncleared_amount
