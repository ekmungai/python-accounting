## Foreign Currencies
An Entity that reports in one currency can hold Accounts in others. This example follows a EUR invoice for an Entity that reports in USD, from posting to settlement:

- the invoice is converted at the rate of its date;
- at a month end the receivable is retranslated at the closing rate, and the next day the retranslation is reversed;
- when the invoice is paid at yet another rate, the exchange difference is posted.

The gain recognised in total is the difference between the rate the invoice was posted at and the rate it was paid at, counted once.

A rate is the number of reporting currency units one unit of the foreign currency is worth, so 1.10 means 1 EUR = 1.10 USD. The library stores the rates you give it and never fetches them.

This example carries on from the `session`, `entity` and `currency` (USD) created in the Usage section of the README.

```python
from datetime import datetime
from decimal import Decimal
from python_accounting.models import Account, Assignment, Currency, ExchangeRate, LineItem
from python_accounting.transactions import ClientInvoice, ClientReceipt
from python_accounting.utils.retranslation import Retranslation

year = datetime.now().year

# The Entity reports in USD and may hold Accounts in other currencies.
entity.currency_id = currency.id
entity.multi_currency = True
euro = Currency(name="Euro", code="EUR", entity_id=entity.id)
session.add(euro)
session.commit()

# 1 EUR = 1.10 USD until 30 March, and 1.20 USD from 31 March.
session.add_all(
    [
        ExchangeRate(
            currency_id=euro.id,
            rate=Decimal("1.10"),
            valid_from=datetime(year, 1, 1),
            valid_to=datetime(year, 3, 30),
            entity_id=entity.id,
        ),
        ExchangeRate(
            currency_id=euro.id,
            rate=Decimal("1.20"),
            valid_from=datetime(year, 3, 31),
            entity_id=entity.id,
        ),
    ]
)

client_account = Account(
    name="EUR Client",
    account_type=Account.AccountType.RECEIVABLE,
    currency_id=euro.id,
    entity_id=entity.id,
)
bank_account = Account(
    name="EUR Bank",
    account_type=Account.AccountType.BANK,
    currency_id=euro.id,
    entity_id=entity.id,
)
revenue_account = Account(
    name="Sales",
    account_type=Account.AccountType.OPERATING_REVENUE,
    currency_id=currency.id,
    entity_id=entity.id,
)
exchange_account = Account(
    name="Exchange Differences",
    account_type=Account.AccountType.NON_OPERATING_REVENUE,
    currency_id=currency.id,
    entity_id=entity.id,
)
session.add_all([client_account, bank_account, revenue_account, exchange_account])
session.flush()
entity.exchange_differences_account_id = exchange_account.id
session.commit()


def post(transaction_type, date, main_account, line_account, amount, **kwargs):
    transaction = transaction_type(
        narration="Foreign currency example",
        transaction_date=date,
        account_id=main_account.id,
        entity_id=entity.id,
        **kwargs,
    )
    session.add(transaction)
    session.flush()

    line_item = LineItem(
        narration="Foreign currency line item",
        account_id=line_account.id,
        amount=amount,
        entity_id=entity.id,
    )
    session.add(line_item)
    session.flush()

    transaction.line_items.add(line_item)
    session.add(transaction)
    transaction.post(session)
    session.commit()
    return transaction
```

The invoice is in EUR, its main Account's currency, and takes the rate in force on its date, 1.10. Every Ledger row keeps the amount in EUR, the rate, and the amount in USD. An Account's balances are in its own currency by default, and in the reporting currency with `local=True`. The Sales Account is in USD, so its balance is in USD whatever the currency of the invoice.

```python
invoice = post(ClientInvoice, datetime(year, 3, 1), client_account, revenue_account, 100)

print(invoice.exchange_rate) # 1.10
print(client_account.closing_balance(session, datetime(year, 3, 1))) # 100
print(client_account.closing_balance(session, datetime(year, 3, 1), local=True)) # 110
print(revenue_account.closing_balance(session, datetime(year, 3, 1))) # -110
```

At the end of March, the receivable is a monetary item, so it is retranslated at the closing rate: EUR 100 at 1.20 is USD 120, a gain of USD 10 (IAS 21.23 and 21.28). Building the `Retranslation` writes nothing, so its lines can be reviewed before they are posted. Posting puts the gain on the Exchange Differences Account as at 31 March and reverses it on 1 April.

```python
march_31 = datetime(year, 3, 31)
retranslation = Retranslation(session, march_31)
line = retranslation.lines[0]
print(line.closing_rate) # 1.20
print(line.local_balance) # 110
print(line.retranslated) # 120
print(line.difference) # 10

retranslation.post(session)
session.commit()

print(client_account.closing_balance(session, march_31, local=True)) # 120
print(exchange_account.closing_balance(session, march_31)) # -10
print(client_account.closing_balance(session, datetime(year, 4, 1), local=True)) # 110
```

On 15 April the client pays EUR 100, received at 1.25. Assigning the receipt to the invoice clears EUR 100 that was posted at 1.10 and is paid at 1.25, so the Assignment posts the realised gain of USD 15 (IAS 21.28) as a Journal Entry in USD. Because the retranslation was reversed, the gain over the whole life of the invoice is USD 15, not USD 25. The receivable is cleared in EUR and in USD.

```python
april_15 = datetime(year, 4, 15)
receipt = post(
    ClientReceipt,
    april_15,
    client_account,
    bank_account,
    100,
    exchange_rate=Decimal("1.25"),
)
assignment = Assignment(
    assignment_date=april_15,
    transaction_id=receipt.id,
    assigned_id=invoice.id,
    assigned_type=invoice.__class__.__name__,
    amount=100,
    entity_id=entity.id,
)
session.add(assignment)
session.commit()

print(assignment.exchange_difference(session)) # -15
print(client_account.closing_balance(session, april_15)) # 0
print(client_account.closing_balance(session, april_15, local=True)) # 0
print(bank_account.closing_balance(session, april_15, local=True)) # 125
print(exchange_account.closing_balance(session, april_15)) # -15
```

The financial statements add amounts in the reporting currency. The gain is on the Exchange Differences Account, a line of its own under Other Income on the Income Statement.
