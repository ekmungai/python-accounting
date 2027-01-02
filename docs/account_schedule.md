## Account Schedule
Account Schedules are similar to statements in that they present chronological records of transactions that have been posted to an account, the difference being that only transactions with outstanding balances, i.e. those that have not been cleared completely are displayed. Schedules can only be created for `Account.AccountType.RECEIVABLE` and `Account.AccountType.PAYABLE` accounts.

**Parameters**: The same as [Account Statements](account_statement.md), but with the additional boolean `schedule = True`.


**Returns** A dictionary with:
- transactions (list): Outstanding clearable Transactions posted to the Account as at the end date.
- total_amount (Decimal): The total amount of the Transactions in the Schedule.
- cleared_amount (Decimal): The amount of the Transactions in the Schedule that has been cleared.
- uncleared_amount (Decimal): The amount of the Transactions in the Schedule that is still outstanding.

Apart from their standard attributes, the Transactions returned also include a `cleared_amount` property which indicates how much of the Transaction has been offset by assignable Transactions, an `uncleared_amount` property which shows the balance yet to be offset and an `age` property which shows in days how long the Transaction has been outstanding.

A Journal Entry is listed with the net amount it posted to the Account, whether the Account is its main Account or that of a Line Item, and whether or not it is compound. It is listed only if it increases what is owed: a debit to a Receivable Account or a credit to a Payable one. One that reduces what is owed is, like a receipt or payment that is not assigned, not deducted from the schedule. To clear an invoice or bill with a Journal Entry, make the client's or supplier's Account its main Account, and assign it. A Journal Entry that was reversed is not listed from the date of the reversal.

A Journal Entry with Line Items on several Receivable or Payable Accounts is outstanding on each, and each is cleared by its own receipts or payments. The properties above are those of the last schedule made, so read them before making the next one.
 
**Example**
```python
account = session.get(Account, account.id)

statement = account.statement(session, None, None, True)

print(statement)

{
    'transactions': [...], 
    'total_amount': 0, 
    'cleared_amount': 0, 
    'uncleared_amount': 0
}
```