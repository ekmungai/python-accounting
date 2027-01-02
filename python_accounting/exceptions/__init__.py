# exceptions/__init__.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

# pylint: disable=too-many-lines

"""
Provides exceptions arising from accounting operations.

"""


class AccountingExeption(Exception):
    """Base accounting exception

    Attributes:
        msg (str): Human readable string describing the exception.
    """

    message: str

    def __str__(self) -> str:
        return f"{self.message}"


class AdjustingReportingPeriodError(AccountingExeption):
    """
    Only Journal Entry Transactions can be recorded for adjusting status Reporting Periods.

    Args:
        reporting_period (ReportingPeriod): The Reporting Period in question.
    """

    def __init__(self, reporting_period) -> None:
        self.message = f"""Only Journal Entry Transactions can be recorded for Reporting
         Period: {reporting_period} which has the Adjusting Status."""
        super().__init__()


class CarriedForwardBalanceError(AccountingExeption):
    """
    A Balance carried forward is the total of an Account, kept by closing the previous
    Reporting Period, and cannot be cleared, changed or deleted.
    """

    def __init__(self) -> None:
        self.message = (
            "A Balance carried forward cannot be cleared, changed or deleted. Clear the "
            "original Transaction, or reopen, correct and close the previous Reporting "
            "Period again."
        )
        super().__init__()


class ClosedReportingPeriodError(AccountingExeption):
    """
    Transactions cannot be recorded for closed reporting periods.

    Args:
        reporting_period (ReportingPeriod): The Reporting Period in question.
    """

    def __init__(self, reporting_period) -> None:
        self.message = f"""Transaction cannot be recorded because Reporting
         Period: {reporting_period} is Closed."""
        super().__init__()


class DuplicateReportingPeriodError(AccountingExeption):
    """An Entity can only have one reporting period per calendar year."""

    def __init__(self) -> None:
        self.message = "A reporting Period already exists for that calendar year."
        super().__init__()


class InvalidAccountTypeError(AccountingExeption):
    """
    The account type must be one of those given in the list.

    Args:
        message (str): A string containing the list of allowed Account Types.
    """

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__()


class HangingTransactionsError(AccountingExeption):
    """
    The account cannot be deleted because it has Transactions in the current reporting period.

    Args:
        model (DeclarativeBase): The model to be deleted.
    """

    def __init__(self, model) -> None:
        self.message = f"""The {model} cannot be deleted because it has Transactions in
         the current reporting period."""
        super().__init__()


class InvalidBalanceAccountError(AccountingExeption):
    """Income Statement Accounts cannot have an opening balance."""

    def __init__(self) -> None:
        self.message = "Income Statement Accounts cannot have an opening balance."
        super().__init__()


class InvalidBalanceDateError(AccountingExeption):
    """
    Unless the Entity allows for mid year balances, the balance date must be earlier than
    its reporting period's start.
    """

    def __init__(self) -> None:
        self.message = "Transaction date must be earlier than the first day of the Balance's Reporting Period."  # pylint: disable=line-too-long
        super().__init__()


class InvalidBalanceTransactionError(AccountingExeption):
    """Balance Transaction must be one of Client Invoice, Supplier Bill or Journal Entry."""

    def __init__(self) -> None:
        self.message = "Balance Transaction must be one of Client Invoice, Supplier Bill or Journal Entry."  # pylint: disable=line-too-long
        super().__init__()


class InvalidCategoryAccountTypeError(AccountingExeption):
    """
    The account type must the same as the category account type.

    Args:
         account_type (Account.AccountType): The account type of the Account.
         category_account_type (Account.AccountType): The account type of the Category.
    """

    def __init__(self, account_type, category_account_type) -> None:
        self.message = (
            f"Cannot assign {account_type} Account to {category_account_type} Category."
        )
        super().__init__()


class InvalidLineItemAccountError(AccountingExeption):
    """
    The Line Item main Account type must be one of those given in the list.

    Args:
         classname (Transaction.TransactionType): The type of the Transaction.
         account_types (list): The list of allowed Account types for the Transaction.
    """

    def __init__(self, classname, account_types: list) -> None:
        self.message = f"""{classname} Transaction Line Item Account type must
         be one of: {', '.join(account_types)}."""
        super().__init__()


class InvalidMainAccountError(AccountingExeption):
    """
    The account type of the transaction must be of the type given.

    Args:
         classname (Transaction.TransactionType): The type of the Transaction.
         account_type (str): The allowed Account type for the Transaction.
    """

    def __init__(self, classname, account_type: str) -> None:
        self.message = (
            f"{classname} Transaction main Account be of type {account_type}."
        )
        super().__init__()


class InvalidTaxAccountError(AccountingExeption):
    """A Tax account must be of type Control."""

    def __init__(self) -> None:
        self.message = "A Tax account must be of type Control."
        super().__init__()


class InvalidTaxChargeError(AccountingExeption):
    """
    A Contra Entry Transaction cannot be charged Tax.

    Args:
         classname (Transaction.TransactionType): The type of the Transaction."""

    def __init__(self, classname) -> None:
        self.message = f"{classname} Transactions cannot be charged Tax."
        super().__init__()


class InvalidTransactionDateError(AccountingExeption):
    """The Transaction date cannot be the exact beginning of the reporting period."""

    def __init__(self) -> None:
        self.message = "The Transaction date cannot be at the exact start of the Reporting Period. Use a Balance object instead."  # pylint: disable=line-too-long
        super().__init__()


class InvalidTransactionFieldError(AccountingExeption):
    """
    A field that the type of a Transaction fixes was given another value.

    Args:
         classname (str): The type of the Transaction.
         field (str): The name of the field.
         value: The only value it can have.
    """

    def __init__(self, classname, field, value) -> None:
        self.message = f"The {field} of a {classname} Transaction must be {value}."
        super().__init__()


class InvalidTransactionTypeError(AccountingExeption):
    """The Transaction type cannot be changed as this would bypass subclass validations."""

    def __init__(self) -> None:
        self.message = "The Transaction type cannot be changed as this would bypass subclass validations."  # pylint: disable=line-too-long
        super().__init__()


class MissingEntityError(AccountingExeption):
    """Accounting objects must all be associated with an Entity."""

    def __init__(self) -> None:
        self.message = "Accounting objects must have an Entity."
        super().__init__()


class MissingSessionEntityError(MissingEntityError, AttributeError):
    """
    The accounting session must have an Entity before it can query or report.

    Attributes:
        entity_id (`int`, optional): The id that was asked for, if no such Entity was found.
    """

    def __init__(self, entity_id=None) -> None:
        super().__init__()
        self.message = (
            "The session has no Entity. Open it with get_session(engine, entity_id=...)"
            " or set session.entity before running queries or reports."
            if entity_id is None
            else f"The session can't be opened: there is no Entity with id {entity_id}."
        )

    def __str__(self) -> str:
        return self.message


class MissingLineItemError(AccountingExeption):
    """A Transaction must have at least one Line Item to be posted."""

    def __init__(self) -> None:
        self.message = "A Transaction must have at least one Line Item to be posted."
        super().__init__()


class MissingMainAccountAmountError(AccountingExeption):
    """A Compound Journal Entry Transaction must have a main account amount."""

    def __init__(self) -> None:
        self.message = (
            "A Compound Journal Entry Transaction must have a main account amount."
        )
        super().__init__()


class MissingReportingPeriodError(AccountingExeption):
    """The Entity does not have a reporting period for the given date."""

    def __init__(self, entity, year) -> None:
        self.message = f"Entity <{entity}> has no reporting period for the year {year}."
        super().__init__()


class MissingTaxAccountError(AccountingExeption):
    """A non Zero Rate Tax must have an associated control account."""

    def __init__(self) -> None:
        self.message = "A non Zero Rate Tax must have an associated Control Account."
        super().__init__()


class MultipleOpenPeriodsError(AccountingExeption):
    """An Entity can only have one reporting period open at a time."""

    def __init__(self) -> None:
        self.message = (
            "There can only be one Open Reporting Period per Entity at a time."
        )
        super().__init__()


class NegativeValueError(AccountingExeption):
    """
    Accounting amounts should not be negative.

    Args:
         classname (DeclarativeBase): The model in question.
         attribute : The model attribute that must be greater than zero.
    """

    def __init__(self, classname, attribute="amount") -> None:
        self.message = f"{classname} {attribute} cannot be negative."
        super().__init__()


class PostedTransactionError(AccountingExeption):
    """Changes are not allowed for a posted Transaction.

    Args:
         message (str): The changes that are not allowed for a posted Transaction.
    """

    def __init__(self, message) -> None:
        self.message = message
        super().__init__()


class RedundantTransactionError(AccountingExeption):
    """
    A Transaction main account cannot be used as the account for any of its Line Items.

    Args:
         line_item (LineItem): The line item in question.
    """

    def __init__(self, line_item) -> None:
        self.message = (
            f"Line Item <{line_item}> Account is the same as the Transaction Account."
        )
        super().__init__()


class YearEndError(AccountingExeption):
    """
    The Reporting Period cannot be closed.

    Args:
        reason (str): Why it cannot be closed.
    """

    def __init__(self, reason) -> None:
        self.message = f"The Reporting Period cannot be closed: {reason}"
        super().__init__()


class InvalidDecimalPlacesError(AccountingExeption):
    """
    The decimal places of a Currency are more than amounts are stored with, or not whole.

    Args:
        code (str): The code of the Currency.
        places: The decimal places given.
    """

    def __init__(self, code, places) -> None:
        self.message = (
            f"The decimal places of {code} must be a whole number from 0 to 4, not {places}."
        )
        super().__init__()


class PermanentRecordError(AccountingExeption):
    """
    A record kept for the audit trail cannot be changed or deleted.

    Args:
        model (str): The name of the model.
    """

    def __init__(self, model) -> None:
        self.message = f"A {model} is permanent and cannot be changed or deleted."
        super().__init__()


class PostedRecordError(AccountingExeption):
    """
    A record used by posted Transactions or opening Balances cannot be changed in a way
    that alters what they report.

    Args:
        model (str): The name of the model being changed.
        fields (list): The fields that cannot be changed.
    """

    def __init__(self, model, fields) -> None:
        self.message = (
            f"The {', '.join(fields)} of the {model} cannot be changed because posted "
            "Transactions or opening Balances use it."
        )
        super().__init__()


class ReversalError(AccountingExeption):
    """
    The Transaction cannot be reversed.

    Args:
        reason (str): Why it cannot be reversed.
    """

    def __init__(self, reason) -> None:
        self.message = f"The Transaction cannot be reversed: {reason}"
        super().__init__()


class SessionEntityError(AccountingExeption):
    """The Session Entity should not be deleted."""

    def __init__(self) -> None:
        self.message = "Cannot delete the session Entity."
        super().__init__()


class UnavailableAccountError(AccountingExeption):
    """
    The Accounts and Taxes of a Transaction's Line Items must belong to its Entity and not
    be deleted.

    Args:
        model (str): The name of the model that is not available.
        ids (list): The ids that are not available to the Transaction.
    """

    def __init__(self, model, ids) -> None:
        self.message = (
            f"No {model} with id {', '.join(map(str, ids))} is available to the "
            "Transaction's Entity."
        )
        super().__init__()


class UnbalancedTransactionError(AccountingExeption):
    """Total Debit amounts do not match total Credit amounts."""

    def __init__(self) -> None:
        self.message = "Total Debit amounts do not match total Credit amounts."
        super().__init__()


class UnassignableTransactionError(AccountingExeption):
    """
    The Transaction type must be one of those given in the list.

    Args:
         line_item (LineItem): The line item in question.
    """

    def __init__(self, classname, transaction_types: list) -> None:
        self.message = f"""{classname} Transaction cannot be assigned. Assignment
         Transaction type must be one of: {', '.join(transaction_types)}."""
        super().__init__()


class UnclearableTransactionError(AccountingExeption):
    """
    The Transaction type must be one of those given in the list.

    Args:
         classname (Transaction.TransactionType): The type of the Transaction.
         transaction_types (list): The list of allowed Transactiom types for the Assignment.
    """

    def __init__(self, classname, transaction_types: list) -> None:
        self.message = f"""{classname} Transaction cannot be cleared. Assignment
         assigned transaction type be must one of: {', '.join(transaction_types)}."""
        super().__init__()


class UnpostedAssignmentError(AccountingExeption):
    """An unposted Transaction cannot be cleared or assigned."""

    def __init__(self) -> None:
        self.message = "An unposted Transaction cannot be cleared or assigned."
        super().__init__()


class SelfClearanceError(AccountingExeption):
    """A Transaction cannot clear/be assigned to itself."""

    def __init__(self) -> None:
        self.message = "A Transaction cannot clear/be assigned to itself."
        super().__init__()


class InvalidAssignmentAccountError(AccountingExeption):
    """The cleared Transaction must be posted to the clearing Transaction's main Account."""

    def __init__(self) -> None:
        self.message = "The main account for the cleared and clearing Transaction must be the same."
        super().__init__()


class InvalidClearanceEntryTypeError(AccountingExeption):
    """
    Transaction Entry increases the Main Account outstanding balance instead of reducing it.

    Args:
         entry_type (Balance.BalanceType): The type of the Transaction entry.
    """

    def __init__(self, entry_type: str) -> None:
        self.message = f"""Transaction {entry_type} entry increases the outstaning balance
         on the account instead of reducing it."""
        super().__init__()


class CompoundTransactionAssignmentError(AccountingExeption):
    """A compound Transaction cannot be assigned. It can be cleared."""

    def __init__(self) -> None:
        self.message = "A compound Transaction cannot be assigned to clear another."
        super().__init__()


class InsufficientBalanceError(AccountingExeption):
    """
    Assigning Transaction does not have suffecient balance to
    clear the amount specified of the assigned.

    Args:
         assigning (str): The type of the Transaction to be assigned.
         amount (Decimal): The amount to be assigned.
         assigned (str): The type of the Transaction to be cleared.

    """

    def __init__(self, assigning: str, amount: float, assigned: str) -> None:
        self.message = f"""{assigning} Transaction doesn't not have sufficient balance
         available to clear {amount} of the {assigned} Transaction."""
        super().__init__()


class OverclearanceError(AccountingExeption):
    """
    The assigned Transaction has already been completely cleared.

    Args:
         assigned (str): The type of the Transaction to be cleared.
    """

    def __init__(self, assigned: str) -> None:
        self.message = (
            f"The {assigned} Transaction has already been completely cleared."
        )
        super().__init__()


class MixedAssignmentError(AccountingExeption):
    """
    An assigned/cleared cannot be cleared/assigned.

    Args:
         previous (str): The role played by the Transaction in a previous Assignment.
         current (str): The role played by the Transaction in the current Assignment.
    """

    def __init__(self, previous: str, current: str) -> None:
        self.message = f"A Transaction that has been {previous} cannot be {current}."
        super().__init__()


class UnverifiedLedgersError(AccountingExeption):
    """
    Some Ledger records fail verification under the hashing settings they are said to be
    hashed with, so re-hashing them would approve whatever changed them.

    Args:
        ledger_ids (list): The ids of the Ledger records that fail verification.
        chain (str): The chain they were checked under.
        algorithm (str): The algorithm they were checked under, if named.
        keyed (bool): Whether they were checked as keyed hashes.
    """

    def __init__(  # pylint: disable=too-many-arguments
        self,
        ledger_ids: list,
        chain: str,
        shown: int = 20,
        algorithm: str = None,
        *,
        keyed: bool = False,
    ) -> None:
        self.ledger_ids = ledger_ids
        listed = ", ".join(str(ledger_id) for ledger_id in ledger_ids[:shown])
        more = f" and {len(ledger_ids) - shown} more" if len(ledger_ids) > shown else ""
        under = f"the '{chain}' chain" + (f" with '{algorithm}'" if algorithm else "")
        under += ", keyed" if keyed else ""
        self.message = (
            f"{len(ledger_ids)} Ledger records fail verification under {under}"
            f" (ids {listed}{more}). Nothing was re-hashed."
        )
        super().__init__()


class WeakHashingAlgorithmError(AccountingExeption):
    """
    New Ledger hashes cannot be written with a weak hashing algorithm, such as 'md5' or
    'sha1' (#70). Records hashed with one can still be verified, and re-hashed to a strong
    one with `rehash_ledgers`.

    Args:
        algorithm (str): The algorithm refused.
        allowed (tuple): The algorithms new hashes may be written with.
    """

    def __init__(self, algorithm: str, allowed: tuple) -> None:
        self.algorithm = algorithm
        self.message = (
            f"New Ledger hashes cannot be written with '{algorithm}'. Use one of "
            f"{', '.join(allowed)}, re-hashing existing records with rehash_ledgers(session, "
            f"from_hashing={{'algorithm': '{algorithm}'}}, to_hashing={{'algorithm': "
            f"'sha256'}}) first."
        )
        super().__init__()


class MixedCurrencyError(AccountingExeption):
    """
    Accounts in different currencies cannot be summed without conversion.

    Args:
        currencies (list): The currency codes that would have been summed.
    """

    def __init__(self, currencies) -> None:
        self.message = (
            "Cannot sum accounts in different currencies: "
            + ", ".join(sorted(currencies))
            + ". Convert the accounts to a single reporting currency first."
        )
        super().__init__()


class ForeignCurrencyError(AccountingExeption):
    """
    An Entity that has a reporting currency and is not multi-currency takes
    no Account, Transaction or Balance in another currency.

    Args:
        entity_name (str): The name of the Entity.
        reporting_currency (str): The code of the Entity's reporting
            currency.
        currency (str): The code of the currency of the record.
        record (str): What the record is, e.g. "a Transaction".
    """

    def __init__(
        self, entity_name, reporting_currency, currency, record="a Transaction"
    ) -> None:
        self.message = (
            f"{entity_name} reports in {reporting_currency} and is not "
            f"multi-currency, so {record} in {currency} cannot "
            "be recorded for it. Set multi_currency on the Entity to allow "
            "other currencies."
        )
        super().__init__()


class ForeignCurrencyAccountError(ForeignCurrencyError):
    """
    An Account in a currency other than the Entity's reporting currency
    cannot be created while the Entity is not multi-currency (M10).
    """

    def __init__(
        self, entity_name, reporting_currency, currency, record="an Account"
    ) -> None:
        super().__init__(entity_name, reporting_currency, currency, record)


class MissingExchangeRateError(AccountingExeption):
    """
    No Exchange Rate is in force for a currency on the date it is needed.

    Args:
        currency (str): The code of the currency.
        date (datetime): The date the rate was needed for.
    """

    def __init__(self, currency, date) -> None:
        self.message = (
            f"No Exchange Rate for {currency} is in force on {date:%Y-%m-%d}. "
            "Add one that covers the date, or set the rate on the "
            "Transaction or Balance itself."
        )
        super().__init__()


class InvalidExchangeRateError(AccountingExeption):
    """
    An exchange rate that cannot be used.

    Args:
        reason (str): Why the rate cannot be used.
    """

    def __init__(self, reason) -> None:
        self.message = f"Invalid exchange rate: {reason}"
        super().__init__()


class OverlappingExchangeRateError(AccountingExeption):
    """
    Two Exchange Rates for the same currency are in force on the same date.

    Args:
        currency (str): The code of the currency.
    """

    def __init__(self, currency) -> None:
        self.message = (
            f"An Exchange Rate for {currency} is already in force for part of "
            "this period. Close the existing rate with valid_to first."
        )
        super().__init__()


class TransactionCurrencyError(AccountingExeption):
    """
    A Line Item Account is in neither the Transaction's currency nor the
    Entity's reporting currency.

    Its amounts could not be added to the Account's balance in its own
    currency, so the Transaction is refused.

    Args:
        account (str): The name of the Account.
        currency (str): The code of the Account's currency.
        allowed (list): The codes of the currencies allowed.
    """

    def __init__(self, account, currency, allowed) -> None:
        self.message = (
            f"{account} is in {currency}, so it cannot be used in this "
            f"Transaction, which allows Accounts in {' or '.join(allowed)} only."
        )
        super().__init__()


class MissingExchangeDifferencesAccountError(AccountingExeption):
    """
    An exchange difference has to be posted, but the Entity has no account for it.

    Args:
        entity (str): The name of the Entity.
    """

    def __init__(self, entity) -> None:
        self.message = (
            f"{entity} has no exchange differences Account. Set "
            "exchange_differences_account_id on the Entity to a Non Operating "
            "Revenue Account in its reporting currency."
        )
        super().__init__()


class InvalidExchangeDifferencesAccountError(AccountingExeption):
    """
    The Entity's exchange differences Account cannot take exchange differences.

    Args:
        reason (str): Why the Account cannot be used.
    """

    def __init__(self, reason) -> None:
        self.message = f"Invalid exchange differences Account: {reason}"
        super().__init__()


class InvalidAssignmentCurrencyError(AccountingExeption):
    """
    A Transaction in a currency other than its Account's cannot be assigned or cleared.

    Such a Transaction, an exchange difference for example, changes only the Account's
    balance in the reporting currency, so there is nothing in the Account's currency for an
    Assignment to match.
    """

    def __init__(self) -> None:
        self.message = (
            "Only Transactions in their Account's currency can be assigned or cleared."
        )
        super().__init__()


class PostedExchangeDifferenceError(AccountingExeption):
    """
    An Assignment whose exchange difference has been posted cannot be changed or deleted.
    """

    def __init__(self) -> None:
        self.message = (
            "The exchange difference of this Assignment has been posted, so the "
            "Assignment cannot be changed or deleted."
        )
        super().__init__()


class ExchangeDifferenceDateError(AccountingExeption):
    """
    An Assignment's exchange difference cannot be posted on the Assignment's date.

    Args:
        date (datetime): The Assignment date.
        reason (str): Why a Journal Entry cannot be recorded on it.
    """

    def __init__(self, date, reason) -> None:
        self.message = (
            f"The exchange difference of this Assignment cannot be posted on {date}, "
            f"because {reason}. Date the Assignment in an open Reporting Period."
        )
        super().__init__()


class FloatAmountError(AccountingExeption):
    """
    A float was passed where a Decimal amount, quantity, or rate was
    expected. A financial library must not guess what a binary float
    meant: Decimal(float) would carry the exact binary expansion into
    the money value, so floats are rejected at the validation boundary
    instead of being coerced silently. Use int, str, or Decimal.

    Args:
        classname (DeclarativeBase): The model in question.
        attribute: The model attribute that must not be a float.
    """

    def __init__(self, classname, attribute="amount") -> None:
        self.message = (
            f"{classname} {attribute} cannot be a float. "
            "Use int, str, or Decimal instead."
        )
        super().__init__()


class UnsavedUserError(AccountingExeption):
    """The User a session acts for must be saved, to have an id to record."""

    def __init__(self) -> None:
        self.message = "Save the User before setting it as the session's user."
        super().__init__()


class UnreportedAccountTypeError(AccountingExeption):
    """
    An Account type with a balance is in none of the sections of a report.

    Args:
        account_types (list): The names of the Account types.
        reports (tuple): The configuration sections of the reports, one of which should show
            them.
    """

    def __init__(self, account_types, reports) -> None:
        sections = " or ".join(f"reports.{report}.sections" for report in reports)
        self.message = (
            f"{', '.join(account_types)} Accounts have a balance the report would leave out. "
            f"Add the type to the account_types of a section under {sections} in the "
            "configuration."
        )
        super().__init__()


class InvalidStatementCategoryError(AccountingExeption):
    """
    The statement category of an Account is not one for its type.

    Args:
        category (Account.StatementCategory): The category given.
        account_type (Account.AccountType): The type of the Account.
        allowed (list): The categories an Account of that type can have.
    """

    def __init__(self, category, account_type, allowed) -> None:
        self.message = f"{account_type} Accounts cannot be in the category '{category}'"
        self.message += (
            f", only in one of: {', '.join(allowed)}." if allowed else ", or in any other."
        )
        super().__init__()


class SessionUserEntityError(AccountingExeption):
    """The User a session acts for must belong to the session's Entity."""

    def __init__(self) -> None:
        self.message = (
            "The session's user belongs to another Entity. Set a User of the session's "
            "Entity, or set ignore_isolation on the session for cross-Entity "
            "administration."
        )
        super().__init__()


class CrossEntityWriteError(AccountingExeption):
    """
    A session bound to one Entity tried to write another Entity's record.

    Entity isolation confined queries, but adding, editing, deleting,
    restoring, destroying or erasing a record of a different Entity
    than the session's was accepted. Such writes are refused; switch
    the session to that Entity first, or set ignore_isolation on the
    session for deliberate cross-Entity administration.

    Args:
        session_entity_id (int): The id of the session's Entity.
        record_entity_id (int): The id of the Entity the record belongs to.
    """

    def __init__(self, session_entity_id, record_entity_id) -> None:
        bound = (
            f"bound to Entity {session_entity_id}"
            if session_entity_id is not None
            else "not bound to an Entity"
        )
        switch = (
            "Switch the session Entity first"
            if session_entity_id is not None
            else "Open the session with get_session(engine, entity_id=...) or set "
            "session.entity first"
        )
        self.message = (
            f"Session is {bound} and cannot write a record of Entity "
            f"{record_entity_id}. {switch}, or "
            "set ignore_isolation for deliberate cross-Entity "
            "administration."
        )
        super().__init__()


class InvalidAmountError(AccountingExeption):
    """
    An amount, quantity or rate that is not a usable number.

    Infinity and NaN would poison every total they entered, and a
    boolean is not an amount even though Python counts True as 1.
    Floats keep their own FloatAmountError.

    Args:
        classname (DeclarativeBase): The model in question.
        attribute: The model attribute that must be a finite number.
        reason (str): Why the value cannot be used.
    """

    def __init__(self, classname, attribute, reason) -> None:
        self.message = f"{classname} {attribute} {reason}."
        super().__init__()


class InvalidCategoryError(AccountingExeption):
    """The Category named by an Account does not belong to its Entity.

    Args:
        category_id (int): The id of the Category that was named.
    """

    def __init__(self, category_id) -> None:
        self.message = (
            f"Category {category_id} was not found for this Entity. "
            "An Account's Category must belong to the same Entity."
        )
        super().__init__()


class InvalidCurrencyError(AccountingExeption):
    """A Currency code or name that cannot be used, or a duplicate code.

    Args:
        reason (str): Why the Currency cannot be saved.
    """

    def __init__(self, reason) -> None:
        self.message = f"Invalid Currency: {reason}"
        super().__init__()


class InvalidUserError(AccountingExeption):
    """A User name or email that cannot be used, or a duplicate email.

    Args:
        reason (str): Why the User cannot be saved.
    """

    def __init__(self, reason) -> None:
        self.message = f"Invalid User: {reason}"
        super().__init__()


class InvalidReportDateError(AccountingExeption):
    """A report date range that cannot be reported on."""
    def __init__(self, reason) -> None:
        self.message = f"Invalid report dates: {reason}"
        super().__init__()


class InvalidAssignmentDateError(AccountingExeption):
    """An Assignment date on which the Assignment cannot be made."""
    def __init__(self, reason) -> None:
        self.message = f"Invalid Assignment date: {reason}"
        super().__init__()


class InvalidAssignmentAmountError(AccountingExeption):
    """An Assignment amount that clears nothing."""
    def __init__(self) -> None:
        self.message = "Assignment amount must be greater than zero."
        super().__init__()


class InvalidEntityError(AccountingExeption):
    """An Entity field that cannot be used."""
    def __init__(self, reason) -> None:
        self.message = f"Invalid Entity: {reason}"
        super().__init__()
