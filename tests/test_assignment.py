# tests/test_assignment.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

from datetime import datetime
import pytest
from dateutil.relativedelta import relativedelta
from python_accounting.transactions import ClientReceipt, ClientInvoice, JournalEntry
from python_accounting.models import Account, Assignment, Balance, LineItem, Transaction
from python_accounting.exceptions import (
    UnassignableTransactionError,
    UnclearableTransactionError,
    NegativeValueError,
    UnpostedAssignmentError,
    SelfClearanceError,
    InvalidAssignmentAccountError,
    InvalidClearanceEntryTypeError,
    CompoundTransactionAssignmentError,
    InsufficientBalanceError,
    OverclearanceError,
    MixedAssignmentError,
)


def test_assignment_entity(session, entity, currency):
    """Tests the relationship between a assignment and its associated entity"""

    account1 = Account(
        name="test account one",
        account_type=Account.AccountType.RECEIVABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    account2 = Account(
        name="test account two",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    account3 = Account(
        name="test account three",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([account1, account2, account3])
    session.flush()

    balance = Balance(
        transaction_date=datetime.now() - relativedelta(years=1),
        transaction_type=Transaction.TransactionType.CLIENT_INVOICE,
        amount=100,
        balance_type=Balance.BalanceType.DEBIT,
        account_id=account1.id,
        entity_id=entity.id,
    )
    session.add(balance)
    session.commit()

    transaction2 = ClientReceipt(
        narration="Test transaction one",
        transaction_date=datetime.now(),
        account_id=account1.id,
        entity_id=entity.id,
    )
    session.add(transaction2)
    session.commit()

    line_item2 = LineItem(
        narration="Test line item two",
        account_id=account3.id,
        amount=50,
        entity_id=entity.id,
    )
    session.add(line_item2)
    session.flush()

    transaction2.line_items.add(line_item2)
    session.add(transaction2)
    session.flush()

    transaction2.post(session)
    # Explicit commit: posting no longer commits the session.
    session.commit()

    assignment = Assignment(
        assignment_date=datetime.now(),
        transaction_id=transaction2.id,
        assigned_id=balance.id,
        assigned_type=balance.__class__.__name__,
        entity_id=entity.id,
        amount=15,
    )
    session.add(assignment)
    session.commit()

    assignment = session.get(Assignment, assignment.id)
    assert assignment.entity.name == "Test Entity"

    assert assignment.assigned(session) == balance
    assert balance.cleared(session) == 15
    assert balance.clearances(session)[0] == assignment
    assert transaction2.balance(session) == 35
    assert transaction2.assignments(session)[0] == assignment

    balance.unclear(session)
    assert not balance.clearances(session)
    assert not transaction2.assignments(session)

    session.rollback()

    assert balance.clearances(session)[0] == assignment
    assert transaction2.assignments(session)[0] == assignment

    transaction2.unassign(session)
    assert not balance.clearances(session)
    assert not transaction2.assignments(session)


def test_assignment_validation(session, entity, currency):
    """Tests the validation of assignment objects"""

    account1 = Account(
        name="test account one",
        account_type=Account.AccountType.RECEIVABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    account2 = Account(
        name="test account two",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    account3 = Account(
        name="test account three",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([account1, account2, account3])
    session.flush()

    transaction1 = ClientInvoice(
        narration="Test transaction one",
        transaction_date=datetime.now(),
        account_id=account1.id,
        entity_id=entity.id,
    )
    session.add(transaction1)
    session.commit()

    line_item1 = LineItem(
        narration="Test line item one",
        account_id=account2.id,
        amount=50,
        entity_id=entity.id,
    )
    session.add(line_item1)
    session.flush()

    transaction1.line_items.add(line_item1)
    session.add(transaction1)
    session.flush()

    transaction1.post(session)
    # Explicit commit: posting no longer commits the session.
    session.commit()

    transaction2 = ClientReceipt(
        narration="Test transaction one",
        transaction_date=datetime.now(),
        account_id=account1.id,
        entity_id=entity.id,
    )
    session.add(transaction2)
    session.commit()

    line_item2 = LineItem(
        narration="Test line item two",
        account_id=account3.id,
        amount=50,
        entity_id=entity.id,
    )
    session.add(line_item2)
    session.flush()

    transaction2.line_items.add(line_item2)
    session.add(transaction2)
    session.flush()

    transaction2.post(session)
    # Explicit commit: posting no longer commits the session.
    session.commit()

    assignment = Assignment(
        assignment_date=datetime.now(),
        transaction_id=transaction1.id,
        assigned_id=transaction1.id,
        assigned_type=transaction1.__class__.__name__,
        entity_id=entity.id,
        amount=15,
    )

    with pytest.raises(UnassignableTransactionError) as e:
        session.add(assignment)
    assert (
        str(e.value)
        == (
            "ClientInvoice Transaction cannot be assigned. Assignment\n"
            "         Transaction type must be one of: Client Receipt, Supplier Payment,"
            " Credit Note, Debit Note, Journal Entry."
        )
    )
    session.expunge(assignment)

    assignment.transaction_id = transaction2.id
    assignment.assigned_id = transaction2.id

    with pytest.raises(UnclearableTransactionError) as e:
        session.add(assignment)
    assert (
        str(e.value)
        == """ClientReceipt Transaction cannot be cleared. Assignment
         assigned transaction type be must one of: Client Invoice, Supplier Bill, Journal Entry."""
    )
    session.expunge(assignment)

    assignment.assigned_id = transaction1.id
    assignment.amount = -1

    with pytest.raises(NegativeValueError) as e:
        session.add(assignment)
    assert str(e.value) == "Assignment amount cannot be negative."

    session.expunge(assignment)
    assignment.amount = 5000

    with pytest.raises(InsufficientBalanceError) as e:
        session.add(assignment)
    assert (
        str(e.value)
        == """ClientReceipt Transaction doesn't not have sufficient balance
         available to clear 5000 of the ClientInvoice Transaction."""
    )

    session.expunge(assignment)

    line_item3 = LineItem(
        narration="Test line item three",
        account_id=account3.id,
        amount=50,
        entity_id=entity.id,
    )
    session.add(line_item3)
    session.flush()

    transaction3 = JournalEntry(
        narration="Test transaction three",
        transaction_date=datetime.now(),
        account_id=account1.id,
        entity_id=entity.id,
    )
    transaction3.line_items.add(line_item3)
    session.add(transaction3)
    session.commit()

    assignment.assigned_id = transaction3.id
    assignment.amount = 15

    with pytest.raises(UnpostedAssignmentError) as e:
        session.add(assignment)
    assert str(e.value) == "An unposted Transaction cannot be cleared or assigned."

    session.expunge(assignment)
    transaction3.post(session)
    # Explicit commit: posting no longer commits the session.
    session.commit()

    assignment.transaction_id = transaction3.id

    with pytest.raises(SelfClearanceError) as e:
        session.add(assignment)
    assert str(e.value) == "A Transaction cannot clear/be assigned to itself."

    session.expunge(assignment)
    account4 = Account(
        name="test account one",
        account_type=Account.AccountType.RECEIVABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(account4)

    line_item4 = LineItem(
        narration="Test line item four",
        account_id=account3.id,
        amount=50,
        entity_id=entity.id,
    )
    session.add(line_item4)
    session.flush()

    transaction4 = JournalEntry(
        narration="Test transaction four",
        transaction_date=datetime.now(),
        account_id=account4.id,
        entity_id=entity.id,
    )
    transaction4.line_items.add(line_item4)
    session.add(transaction4)

    transaction4.post(session)
    # Explicit commit: posting no longer commits the session.
    session.commit()

    assignment.assigned_id = transaction4.id

    with pytest.raises(InvalidAssignmentAccountError) as e:
        session.add(assignment)
    assert (
        str(e.value)
        == "The main account for the cleared and clearing Transaction must be the same."
    )

    session.expunge(assignment)

    line_item5 = LineItem(
        narration="Test line item five",
        account_id=account3.id,
        amount=50,
        entity_id=entity.id,
    )
    session.add(line_item5)
    session.flush()

    transaction5 = JournalEntry(
        narration="Test transaction five",
        transaction_date=datetime.now(),
        account_id=account1.id,
        entity_id=entity.id,
    )
    transaction5.line_items.add(line_item5)
    session.add(transaction5)
    transaction5.post(session)
    # Explicit commit: posting no longer commits the session.
    session.commit()

    assignment.assigned_id = transaction5.id

    with pytest.raises(InvalidClearanceEntryTypeError) as e:
        session.add(assignment)
    assert (
        str(e.value)
        == """Transaction Credit entry increases the outstaning balance
         on the account instead of reducing it."""
    )

    session.expunge(assignment)
    transaction5.compound = True
    with pytest.raises(CompoundTransactionAssignmentError) as e:
        session.add(assignment)
    assert str(e.value) == "A compound Transaction cannot be cleared or assigned."

    session.expunge(assignment)
    session.expunge(transaction5)

    line_item6 = LineItem(
        narration="Test line item six",
        account_id=account3.id,
        amount=50,
        entity_id=entity.id,
    )
    session.add(line_item6)
    session.flush()

    transaction6 = JournalEntry(
        narration="Test transaction six",
        transaction_date=datetime.now(),
        account_id=account1.id,
        entity_id=entity.id,
    )
    transaction6.line_items.add(line_item6)
    session.add(transaction6)
    transaction6.post(session)
    # Explicit commit: posting no longer commits the session.
    session.commit()

    assignment.assigned_id = transaction1.id
    assignment.amount = 40
    session.add(assignment)
    session.commit()

    assignment = Assignment(
        assignment_date=datetime.now(),
        transaction_id=transaction6.id,
        assigned_id=transaction1.id,
        assigned_type=transaction1.__class__.__name__,
        entity_id=entity.id,
        amount=15,
    )

    with pytest.raises(OverclearanceError) as e:
        session.add(assignment)
    assert (
        str(e.value)
        == "The ClientInvoice Transaction has already been completely cleared."
    )

    session.expunge(assignment)

    line_item7 = LineItem(
        narration="Test line item seven",
        account_id=account3.id,
        amount=50,
        entity_id=entity.id,
    )
    session.add(line_item7)
    session.flush()

    transaction7 = JournalEntry(
        narration="Test transaction seven",
        transaction_date=datetime.now(),
        account_id=account1.id,
        entity_id=entity.id,
        credited=False,
    )
    transaction7.line_items.add(line_item7)
    session.add(transaction7)
    transaction7.post(session)
    # Explicit commit: posting no longer commits the session.
    session.commit()

    session.add(
        Assignment(
            assignment_date=datetime.now(),
            transaction_id=transaction3.id,
            assigned_id=transaction7.id,
            assigned_type=transaction7.__class__.__name__,
            entity_id=entity.id,
            amount=5,
        )
    )
    session.flush()

    assignment = Assignment(
        assignment_date=datetime.now(),
        transaction_id=transaction7.id,
        assigned_id=transaction3.id,
        assigned_type=transaction3.__class__.__name__,
        entity_id=entity.id,
        amount=5,
    )
    session.add(assignment)

    with pytest.raises(MixedAssignmentError) as e:
        session.flush()
    assert str(e.value) == "A Transaction that has been Cleared cannot be Assigned."

    session.expunge(assignment)

    line_item8 = LineItem(
        narration="Test line item eight",
        account_id=account3.id,
        amount=50,
        entity_id=entity.id,
    )
    session.add(line_item8)
    session.flush()

    transaction8 = JournalEntry(
        narration="Test transaction eight",
        transaction_date=datetime.now(),
        account_id=account1.id,
        entity_id=entity.id,
    )
    transaction8.line_items.add(line_item8)
    session.add(transaction8)
    transaction8.post(session)
    # Explicit commit: posting no longer commits the session.
    session.commit()

    session.add(
        Assignment(
            assignment_date=datetime.now(),
            transaction_id=transaction8.id,
            assigned_id=transaction7.id,
            assigned_type=transaction5.__class__.__name__,
            entity_id=entity.id,
            amount=5,
        )
    )

    session.commit()

    line_item9 = LineItem(
        narration="Test line item nine",
        account_id=account3.id,
        amount=50,
        entity_id=entity.id,
    )
    session.add(line_item9)
    session.flush()

    transaction9 = JournalEntry(
        narration="Test transaction nine",
        transaction_date=datetime.now(),
        account_id=account1.id,
        entity_id=entity.id,
        credited=False,
    )
    transaction9.line_items.add(line_item9)
    session.add(transaction9)
    transaction9.post(session)
    # Explicit commit: posting no longer commits the session.
    session.commit()

    assignment = Assignment(
        assignment_date=datetime.now(),
        transaction_id=transaction9.id,
        assigned_id=transaction8.id,
        assigned_type=transaction8.__class__.__name__,
        entity_id=entity.id,
        amount=5,
    )

    with pytest.raises(MixedAssignmentError) as e:
        session.add(assignment)
    assert str(e.value) == "A Transaction that has been Assigned cannot be Cleared."


def test_bulk_assignment(session, entity, currency):
    """Tests the bulk assignment of a clearing Transaction"""

    revenue = Account(
        name="revenue account",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    client = Account(
        name="client account",
        account_type=Account.AccountType.RECEIVABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    bank = Account(
        name="Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )

    session.add_all([revenue, client, bank])
    session.flush()

    balance = Balance(
        transaction_date=datetime.now() - relativedelta(years=1),
        transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
        amount=75,
        balance_type=Balance.BalanceType.DEBIT,
        account_id=client.id,
        entity_id=entity.id,
    )
    session.add(balance)

    invoice = ClientInvoice(
        narration="Test transaction one",
        transaction_date=datetime.now(),
        account_id=client.id,
        entity_id=entity.id,
    )
    session.add(invoice)
    session.commit()

    line_item1 = LineItem(
        narration="Test line item one",
        account_id=revenue.id,
        amount=100,
        entity_id=entity.id,
    )
    session.add(line_item1)
    session.flush()

    invoice.line_items.add(line_item1)
    session.add(invoice)
    session.flush()

    invoice.post(session)
    # Explicit commit: posting no longer commits the session.
    session.commit()

    receipt = ClientReceipt(
        narration="Client Receipt",
        transaction_date=datetime.now(),
        account_id=client.id,
        entity_id=entity.id,
    )
    session.add(receipt)
    session.commit()

    line_item2 = LineItem(
        narration="Test line item two",
        account_id=bank.id,
        amount=100,
        entity_id=entity.id,
    )
    session.add(line_item2)
    session.flush()

    receipt.line_items.add(line_item2)
    session.add(receipt)
    session.flush()

    receipt.post(session)
    # Explicit commit: posting no longer commits the session.
    session.commit()

    receipt.bulk_assign(session)

    assignments = receipt.assignments(session)
    assert len(assignments) == 2
    assert assignments[0].amount == 75
    assert assignments[1].amount == 25

    assert balance.cleared(session) == 75
    assert invoice.cleared(session) == 25


def _assignment_accounts(session, entity, currency):
    """Creates the accounts used by assignment update tests."""
    client = Account(
        name="test client",
        account_type=Account.AccountType.RECEIVABLE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    revenue = Account(
        name="test revenue",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    bank = Account(
        name="test bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([client, revenue, bank])
    session.flush()
    return client, revenue, bank


def test_assignment_amount_update(session, entity, currency, post_document):
    """Tests that increasing an assignment checks the receipt balance without double counting."""

    client, revenue, bank = _assignment_accounts(session, entity, currency)
    invoice = post_document(ClientInvoice, client, revenue, datetime.now(), "100")
    receipt = post_document(ClientReceipt, client, bank, datetime.now(), "100")

    assignment = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt.id,
        assigned_id=invoice.id,
        assigned_type=invoice.__class__.__name__,
        entity_id=entity.id,
        amount=40,
    )
    session.add(assignment)
    session.commit()

    assignment = session.get(Assignment, assignment.id)
    assignment.amount = 70
    session.commit()

    assert invoice.cleared(session) == 70
    assert receipt.balance(session) == 30


def test_assignment_amount_update_clearance(session, entity, currency, post_document):
    """Tests that increasing an assignment checks the invoice clearance without double counting."""

    client, revenue, bank = _assignment_accounts(session, entity, currency)
    invoice = post_document(ClientInvoice, client, revenue, datetime.now(), "100")
    receipt = post_document(ClientReceipt, client, bank, datetime.now(), "200")

    assignment = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt.id,
        assigned_id=invoice.id,
        assigned_type=invoice.__class__.__name__,
        entity_id=entity.id,
        amount=40,
    )
    session.add(assignment)
    session.commit()

    assignment = session.get(Assignment, assignment.id)
    assignment.amount = 70
    session.commit()

    assert invoice.cleared(session) == 70
    assert receipt.balance(session) == 130


def test_assignment_amount_update_rejected(session, entity, currency, post_document):
    """Tests that an increase beyond the limits is still rejected."""

    client, revenue, bank = _assignment_accounts(session, entity, currency)
    invoice = post_document(ClientInvoice, client, revenue, datetime.now(), "100")
    receipt = post_document(ClientReceipt, client, bank, datetime.now(), "100")

    assignment = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt.id,
        assigned_id=invoice.id,
        assigned_type=invoice.__class__.__name__,
        entity_id=entity.id,
        amount=40,
    )
    session.add(assignment)
    session.commit()
    assignment_id = assignment.id

    assignment = session.get(Assignment, assignment_id)
    assignment.amount = 110

    with pytest.raises(InsufficientBalanceError):
        session.commit()
    session.rollback()

    assert session.get(Assignment, assignment_id).amount == 40


def test_assignment_date_update(session, entity, currency, post_document):
    """Tests that re-saving a fully allocated assignment does not count its row twice."""

    client, revenue, bank = _assignment_accounts(session, entity, currency)
    invoice = post_document(ClientInvoice, client, revenue, datetime.now(), "100")
    receipt = post_document(ClientReceipt, client, bank, datetime.now(), "100")

    first = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt.id,
        assigned_id=invoice.id,
        assigned_type=invoice.__class__.__name__,
        entity_id=entity.id,
        amount=50,
    )
    second = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt.id,
        assigned_id=invoice.id,
        assigned_type=invoice.__class__.__name__,
        entity_id=entity.id,
        amount=50,
    )
    session.add_all([first, second])
    session.commit()

    first = session.get(Assignment, first.id)
    # Re-dated within the day: an Assignment cannot predate its invoice.
    first.assignment_date = datetime.now()
    session.commit()

    assert invoice.cleared(session) == 100
    assert receipt.balance(session) == 0


def test_assignment_repoint_invoice(session, entity, currency, post_document):
    """Tests that moving an assignment to another invoice frees the old invoice."""

    client, revenue, bank = _assignment_accounts(session, entity, currency)
    invoice1 = post_document(ClientInvoice, client, revenue, datetime.now(), "100")
    invoice2 = post_document(ClientInvoice, client, revenue, datetime.now(), "100")
    receipt = post_document(ClientReceipt, client, bank, datetime.now(), "300")

    assignment = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt.id,
        assigned_id=invoice1.id,
        assigned_type=invoice1.__class__.__name__,
        entity_id=entity.id,
        amount=40,
    )
    session.add(assignment)
    session.commit()

    assignment = session.get(Assignment, assignment.id)
    assignment.assigned_id = invoice2.id
    assignment.assigned_type = invoice2.__class__.__name__
    session.commit()

    assert invoice1.cleared(session) == 0
    assert invoice2.cleared(session) == 40
    assert receipt.balance(session) == 260


def test_assignment_repoint_invoice_clearance(
    session, entity, currency, post_document
):
    """Tests that moving an assignment checks the clearance of its new invoice."""

    client, revenue, bank = _assignment_accounts(session, entity, currency)
    invoice1 = post_document(ClientInvoice, client, revenue, datetime.now(), "100")
    invoice2 = post_document(ClientInvoice, client, revenue, datetime.now(), "100")
    receipt1 = post_document(ClientReceipt, client, bank, datetime.now(), "300")
    receipt2 = post_document(ClientReceipt, client, bank, datetime.now(), "300")

    first = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt1.id,
        assigned_id=invoice1.id,
        assigned_type=invoice1.__class__.__name__,
        entity_id=entity.id,
        amount=40,
    )
    second = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt2.id,
        assigned_id=invoice2.id,
        assigned_type=invoice2.__class__.__name__,
        entity_id=entity.id,
        amount=80,
    )
    session.add_all([first, second])
    session.commit()
    first_id = first.id

    first = session.get(Assignment, first_id)
    first.assigned_id = invoice2.id
    first.assigned_type = invoice2.__class__.__name__

    with pytest.raises(OverclearanceError):
        session.commit()
    session.rollback()

    assert session.get(Assignment, first_id).assigned_id == invoice1.id
    assert invoice2.cleared(session) == 80


def test_assignment_repoint_receipt_balance(session, entity, currency, post_document):
    """Tests that moving an assignment checks the balance of its new receipt."""

    client, revenue, bank = _assignment_accounts(session, entity, currency)
    invoice1 = post_document(ClientInvoice, client, revenue, datetime.now(), "100")
    invoice2 = post_document(ClientInvoice, client, revenue, datetime.now(), "200")
    receipt1 = post_document(ClientReceipt, client, bank, datetime.now(), "200")
    receipt2 = post_document(ClientReceipt, client, bank, datetime.now(), "200")

    first = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt1.id,
        assigned_id=invoice1.id,
        assigned_type=invoice1.__class__.__name__,
        entity_id=entity.id,
        amount=40,
    )
    second = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt2.id,
        assigned_id=invoice2.id,
        assigned_type=invoice2.__class__.__name__,
        entity_id=entity.id,
        amount=180,
    )
    session.add_all([first, second])
    session.commit()
    first_id = first.id

    first = session.get(Assignment, first_id)
    first.transaction_id = receipt2.id

    with pytest.raises(InsufficientBalanceError):
        session.commit()
    session.rollback()

    assert session.get(Assignment, first_id).transaction_id == receipt1.id
    assert receipt2.balance(session) == 20


def test_assignment_batch_update_overclearance(
    session, entity, currency, post_document
):
    """Tests that raising several pending assignments still rejects an over-clearance."""

    client, revenue, bank = _assignment_accounts(session, entity, currency)
    invoice = post_document(ClientInvoice, client, revenue, datetime.now(), "100")
    receipt = post_document(ClientReceipt, client, bank, datetime.now(), "400")

    first = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt.id,
        assigned_id=invoice.id,
        assigned_type=invoice.__class__.__name__,
        entity_id=entity.id,
        amount=30,
    )
    second = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt.id,
        assigned_id=invoice.id,
        assigned_type=invoice.__class__.__name__,
        entity_id=entity.id,
        amount=30,
    )
    session.add_all([first, second])
    session.commit()

    first = session.get(Assignment, first.id)
    second = session.get(Assignment, second.id)
    first.amount = 60
    second.amount = 60

    with pytest.raises(OverclearanceError):
        session.commit()
    session.rollback()

    assert invoice.cleared(session) == 60


def test_assignment_batch_update_within_limits(
    session, entity, currency, post_document
):
    """Tests that raising several pending assignments counts their new amounts together."""

    client, revenue, bank = _assignment_accounts(session, entity, currency)
    invoice = post_document(ClientInvoice, client, revenue, datetime.now(), "100")
    receipt = post_document(ClientReceipt, client, bank, datetime.now(), "400")

    first = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt.id,
        assigned_id=invoice.id,
        assigned_type=invoice.__class__.__name__,
        entity_id=entity.id,
        amount=30,
    )
    second = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt.id,
        assigned_id=invoice.id,
        assigned_type=invoice.__class__.__name__,
        entity_id=entity.id,
        amount=30,
    )
    session.add_all([first, second])
    session.commit()

    first = session.get(Assignment, first.id)
    second = session.get(Assignment, second.id)
    first.amount = 50
    second.amount = 50
    session.commit()

    assert invoice.cleared(session) == 100
    assert receipt.balance(session) == 300


def test_assignment_delete_and_raise_sibling(session, entity, currency, post_document):
    """Tests that an assignment deleted in the same flush no longer counts towards the limits."""

    client, revenue, bank = _assignment_accounts(session, entity, currency)
    invoice = post_document(ClientInvoice, client, revenue, datetime.now(), "100")
    receipt = post_document(ClientReceipt, client, bank, datetime.now(), "100")

    first = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt.id,
        assigned_id=invoice.id,
        assigned_type=invoice.__class__.__name__,
        entity_id=entity.id,
        amount=50,
    )
    second = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt.id,
        assigned_id=invoice.id,
        assigned_type=invoice.__class__.__name__,
        entity_id=entity.id,
        amount=50,
    )
    session.add_all([first, second])
    session.commit()

    session.delete(first)
    second.amount = 100
    session.commit()

    assert invoice.cleared(session) == 100
    assert receipt.balance(session) == 0
