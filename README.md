
Python Accounting
==================
[![Build Status](https://github.com/ekmungai/python-accounting/workflows/Python%20package/badge.svg)](https://github.com/ekmungai/python-accounting/actions)

Python Accounting is a Double Entry Bookkeeping python library.
Unlike other similar libraries, Python Accounting focuses on the generation of Financial Reports:
it produces the primary financial statements in a presentation consistent with US GAAP (ASC 205, 210, 220, 230, 505) and IFRS (IAS 1, IAS 7).
See `docs/presentation_mapping.md` for how each statement maps to the standards, what is
still missing, and what is left to the preparer.

The library is designed to be fully customizable, supports multiple Entities (Companies), Account 
Categorization, Transaction assignment, Opening Balances and Taxation. Each Ledger's hash covers its own
fields and the hash of the Ledger before it. By default (`chain = "legacy"`) that is the record whose id is
one less; with the opt-in `chain = "entity"` under `[hashing]` it is the previous Ledger of the same Entity,
whose id each Ledger also records. The chain is a detection mechanism, not a write barrier: a change made
directly in the database is possible, and it is only reported when a check is run explicitly. Unless the
hashes are keyed, the salt only starts the chain, so someone who can write to the database can change a row
and recompute the hashes after it without knowing the salt; the chain catches changes that were not
recomputed, not a determined rewrite. With `keyed = true` under `[hashing]` every hash is an HMAC keyed
with the salt, so recomputing any hash needs the salt, which the database does not hold. Set your own salt
rather than the demonstration value in `config.toml` all the same, so the first record of each chain cannot
be forged either. See Configuration below for what the hashes do and do not prove. Run
`verify_ledger(session)` from `python_accounting.utils.ledger_verification` after a restore, before a close, or on a schedule — never on
every read or commit. It returns one mismatch per bad Ledger, naming the Ledger id, the Entity, and the
expected versus stored hash, and flags NULL hashes and broken predecessor links; an empty list means the
chain verifies. `verify_transactions(session)` checks that each posted Transaction's Ledgers balance and match
the document. Neither can tell that the latest postings are gone altogether, so keep a
`ledger_checkpoint(session)` outside the database and compare it with `verify_checkpoint`. `Transaction.is_secure` is the per-transaction check, and an unposted Transaction with no
Ledgers reports False. Apart from the standard
set of Financial Reports, the Library also provides convenient Receivable (Client) and Payable (Supplier) 
such as Account Statements and Schedules, as well as an Aging Schedule for all outstanding balances grouped 
by configurable time periods (Current, 31 - 90 days, 91 - 180 days etc).

This library is a community initiative of [microbooks.io](https://microbooks.io).

## Installation

You can use [pip](https://pip.pypa.io/en/stable/) to install. The library requires python 3.11+.

```bash
pip install python-accounting
```

The database drivers are optional extras, so only the driver of the database you use is installed:

```bash
pip install "python-accounting[postgres]"     # psycopg2
pip install "python-accounting[mysql]"        # mysqlclient
```

Both drivers are built from source, so a compiler and the client library of that database are needed first. On Debian and Ubuntu:

```bash
apt-get install gcc pkg-config python3-dev libpq-dev                  # PostgreSQL
apt-get install gcc pkg-config python3-dev default-libmysqlclient-dev # MySQL / MariaDB
```

SQLite needs no extra.

## Usage
Full documentation for the library can be found on [readthedocs](https://python-accounting.readthedocs.io/en/latest/).

To use the Library, we first need to configure it.

```python
from python_accounting.config import config
from python_accounting.models import Base
from sqlalchemy import create_engine

database = config.database
engine = create_engine(database["url"])

Base.metadata.create_all(engine) # run migrations to create tables
```

Now we can create the reporting Entity and its reporting Currency.

```python
from python_accounting.database.session import get_session
from python_accounting.models import Entity, Currency

session = get_session(engine)

entity = Entity(name="Example Company")
session.add(entity)
session.commit() # This automatically sets up a Reporting Period for the Entity

currency = Currency(name="US Dollars", code="USD", entity_id=entity.id)
session.add(currency)
session.commit()

entity.currency_id = currency.id # the Entity's reporting currency
session.commit()
```
The session stays open for the rest of this guide. In an application, close it when you're done, for example by using `with get_session(engine) as session:` around the work.

A session belongs to one Entity. It takes the Entity of the first record added to it. When a later session starts with a query or a report, as a web request often does, say which Entity it is for:

```python
with get_session(engine, entity_id=entity.id) as request_session:
    ... # queries and reports in request_session only see this Entity
```

The caller owns the transaction: the library never commits the session. Posting a Transaction, deleting, restoring or destroying a record, and running the reporting-period repair all flush but do not commit, so commit explicitly when your unit of work is complete — and a failure part-way through leaves nothing committed.

**Entity isolation is a convenience for trusted code, not a security boundary.** A session is bound to one Entity, and its queries are confined to that Entity's records, so ordinary application code does not mix two Entities' books by accident. It does not stop code that sets out to cross the line: `ignore_isolation` is available to any caller, statements on a table such as `update(Account.__table__)` are not filtered, and a plain SQLAlchemy Session bypasses the library's isolation, validation and Ledger hashing altogether. If untrusted code or tenants must be kept apart, enforce that outside the library, for example with separate databases or database-level permissions, and treat anyone who can write to the database as able to change the books.

An Entity reports in one currency, its reporting currency. With `multi_currency` set it can also hold Accounts in other currencies: amounts are converted to the reporting currency at the Exchange Rate in force, every Ledger row keeps both amounts, and the reports add the converted amounts, so they add like with like. See Foreign currencies below. While `multi_currency` is not set, creating an Account in a currency other than the reporting currency is refused. An Entity with no reporting currency set converts nothing, and its reports refuse to add accounts in different currencies together.

Next we'll setup the chart of Accounts.

```python
from python_accounting.models import Account

tax_account = Account(
    name="Tax Account",
    account_type=Account.AccountType.CONTROL,
    currency_id=currency.id,
    entity_id=entity.id,
)
bank_account = Account(
    name="Bank Account",
    account_type=Account.AccountType.BANK,
    currency_id=currency.id,
    entity_id=entity.id,
)
revenue_account = Account(
    name="Revenue Account",
    account_type=Account.AccountType.OPERATING_REVENUE,
    currency_id=currency.id,
    entity_id=entity.id,
)
client_account = Account(
    name="Client Account",
    account_type=Account.AccountType.RECEIVABLE,
    currency_id=currency.id,
    entity_id=entity.id,
)
supplier_account = Account(
    name="Supplier Account",
    account_type=Account.AccountType.PAYABLE,
    currency_id=currency.id,
    entity_id=entity.id,
)
opex_account = Account(
    name="Opex Account",
    account_type=Account.AccountType.OPERATING_EXPENSE,
    currency_id=currency.id,
    entity_id=entity.id,
)
expense_account = Account(
    name="Expense Account",
    account_type=Account.AccountType.DIRECT_EXPENSE,
    currency_id=currency.id,
    entity_id=entity.id,
)
asset_account = Account(
    name="Asset Account",
    account_type=Account.AccountType.NON_CURRENT_ASSET,
    currency_id=currency.id,
    entity_id=entity.id,
)    

session.add_all([
    tax_account, 
    bank_account, 
    revenue_account, 
    client_account, 
    supplier_account, 
    opex_account, 
    expense_account,  
    asset_account
])
session.commit()
```
Before we can start creating Transactions, we need some Taxes.

```python
from python_accounting.models import Tax

output_tax = Tax(
    name="Output Vat",
    code="OTPT",
    account_id=tax_account.id, # This account was created earlier
    rate=20,
    entity_id=entity.id,
)
input_tax = Tax(
    name="Input Vat",
    code="INPT",
    account_id=tax_account.id,
    rate=10,
    entity_id=entity.id,
)
session.add_all([output_tax, input_tax])
session.commit()
```

With the Accounts and Taxes in place, we can now prepare some Transactions.

```python
from datetime import datetime 
from python_accounting.transactions import CashSale

cash_sale = CashSale(
    narration="Cash Sale Transaction",
    transaction_date=datetime.now(),
    account_id=bank_account.id,
    entity_id=entity.id,
)
session.add(cash_sale)
session.flush() # Intermediate save does not record the transaction in the Ledger

```
So far the Transaction has only one side of the double entry, so we create a Line Item for the other side:

```python
from python_accounting.models import LineItem

cash_sale_line_item = LineItem(
    narration="Cash Sale line item",
    account_id=revenue_account.id,
    amount=100,
    tax_id=output_tax.id,
    entity_id=entity.id,
)
session.add(cash_sale_line_item)
session.flush()

cash_sale.line_items.add(cash_sale_line_item)
session.add(cash_sale)
cash_sale.post(session) # This posts the Transaction to the Ledger
session.commit()

```
Now the rest of the Transactions.
```python
from python_accounting.transactions import (
    CashSale,
    ClientInvoice,
    CashPurchase,
    SupplierBill,
    ClientReceipt,
    JournalEntry,
)

client_invoice = ClientInvoice(
    narration="Client Invoice Transaction",
    transaction_date=datetime.now(),
    account_id=client_account.id,
    entity_id=entity.id,
)
session.add(client_invoice)
session.flush()

client_invoice_line_item = LineItem(
    narration="Client Invoice line item",
    account_id=revenue_account.id,
    amount=50,
    quantity=3,
    tax_id=output_tax.id,
    entity_id=entity.id,
)
session.add(client_invoice_line_item)
session.flush()

client_invoice.line_items.add(client_invoice_line_item)
session.add(client_invoice)
client_invoice.post(session)
session.commit()

cash_purchase = CashPurchase(
    narration="Cash Purchase Transaction",
    transaction_date=datetime.now(),
    account_id=bank_account.id,
    entity_id=entity.id,
)
session.add(cash_purchase)
session.flush()

cash_purchase_line_item = LineItem(
    narration="Cash Purchase line item",
    account_id=opex_account.id,
    amount=25,
    quantity=4,
    tax_id=input_tax.id,
    entity_id=entity.id,
)
session.add(cash_purchase_line_item)
session.flush()

cash_purchase.line_items.add(cash_purchase_line_item)
session.add(cash_purchase)
cash_purchase.post(session)
session.commit()

supplier_bill = SupplierBill(
    narration="Credit Purchase Transaction",
    transaction_date=datetime.now(),
    account_id=supplier_account.id,
    entity_id=entity.id,
)
session.add(supplier_bill)
session.flush()

supplier_bill_line_item = LineItem(
    narration="Credit Purchase line item",
    account_id=asset_account.id,
    amount=25,
    quantity=4,
    tax_id=input_tax.id,
    entity_id=entity.id,
)
session.add(supplier_bill_line_item)
session.flush()

supplier_bill.line_items.add(supplier_bill_line_item)
session.add(supplier_bill)
supplier_bill.post(session)
session.commit()

journal_entry = JournalEntry(
    narration="Journal Entry Transaction",
    transaction_date=datetime.now(),
    account_id=bank_account.id,
    entity_id=entity.id,
)
session.add(journal_entry)
session.flush() 

journal_entry_line_item = LineItem(
    narration="Journal Entry line item",
    account_id=expense_account.id,
    amount=30,
    entity_id=entity.id,
)
session.add(journal_entry_line_item)
session.flush()

journal_entry.line_items.add(journal_entry_line_item)
session.add(journal_entry)
journal_entry.post(session)
session.commit()

client_receipt = ClientReceipt(
    narration="Client Receipt Transaction",
    transaction_date=datetime.now(),
    account_id=client_account.id,
    entity_id=entity.id,
)
session.add(client_receipt)
session.flush()

client_receipt_line_item = LineItem(
    narration="Client Receipt line item",
    account_id=bank_account.id,
    amount=50,
    quantity=1,
    entity_id=entity.id,
)
session.add(client_receipt_line_item)
session.flush()

client_receipt.line_items.add(client_receipt_line_item)
session.add(client_receipt)
client_receipt.post(session)
session.commit()
```
We can assign the Receipt to partially clear the Invoice above:

```python
from python_accounting.models import Assignment


print(client_invoice.cleared(session)) # 0: The Invoice has not been cleared at all
print(client_receipt.balance(session)) # 50: The Receipt has not been assigned

assignment = Assignment(
    assignment_date=datetime.now(),
    transaction_id=client_receipt.id,
    assigned_id=client_invoice.id,
    assigned_type=client_invoice.__class__.__name__,
    entity_id=entity.id,
    amount=15,
)
session.add(assignment)
session.commit()

print(client_invoice.cleared(session)) # 15 
print(client_receipt.balance(session)) # 35

```
We are now ready to generate some reports, starting with the Income Statement (Profit and Loss).

```python
from python_accounting.reports import IncomeStatement

income_statement = IncomeStatement(session) 

print(income_statement)

               Example Company
               Income Statement
 For the period: 01, Jan 2024 to 23, Feb 2024

Operating Revenues
    Operating Revenue                250.0000 (100 cash sales + 150 credit sales)

Cost of Sales
    Cost of Sales                    100.0000 (cash purchase)
                              _______________
Gross Profit                         150.0000


Other Income
                              _______________
Gross Profit plus Other Income       150.0000


Operating Expenses
    Direct Expense                    30.0000
                              _______________
Total Expenses                        30.0000

                              _______________
Net Profit                           120.0000
                              ===============
```

The Balance Sheet.

```python
from python_accounting.reports import BalanceSheet

balance_sheet = BalanceSheet(session) 

print(balance_sheet)

               Example Company
                Balance Sheet
 For the period: 01, Jan 2024 to 23, Feb 2024

Assets
    Non Current Asset                100.0000 (asset purchase)
    Bank                              30.0000 (120 cash sale - 110 cash purchase + 50 
                                              client receipt - 30 journal entry)
    Receivable                       130.0000 (150 credit sale + 30 Tax - 50 client receipt)
                              _______________
Total Current Assets                 160.0000

                              _______________
Total Non-Current Assets             100.0000

                              _______________
Total Assets                         260.0000


Liabilities
    Control                           30.0000 (Taxes: 20 cash sale + 30 credit sale - 10 cash 
                                              purchase - 10 credit purchase)
    Payable                          110.0000 (100 credit purchase + 10 Tax)
                              _______________
Total Current Liabilities            140.0000

                              _______________
Total Non-Current Liabilities               0

                              _______________
Total Liabilities                    140.0000

                              _______________
Net Assets                           120.0000
                              ===============

Equity
                              _______________
Total Equity                         120.0000
                              ===============
```
The Statement of Changes in Equity, which shows the movement in equity over the period with
the period's net profit going into retained earnings.

```python
from python_accounting.reports import StatementOfChangesInEquity

statement_of_changes_in_equity = StatementOfChangesInEquity(session)

print(statement_of_changes_in_equity)

                               Example Company                               
                        Statement of Changes in Equity                       
                 For the period: 01, Jan 2024 to 23, Feb 2024                

                                      Opening        Movement         Closing
    Net profit for the period                        120.0000                
                                                              _______________
    Total Equity                            0        120.0000        120.0000
                                                              ===============
```
And finally The Cashflow Statement.

```python
from python_accounting.reports import CashflowStatement

cashflow_statement = CashflowStatement(session) 

print(cashflow_statement)

               Example Company
              Cashflow Statement
 For the period: 01, Jan 2024 to 23, Feb 2024

Operating Cash Flow
    Net Profit                       120.0000
    Receivables                     -130.0000
    Payables                         110.0000
    Taxation                          30.0000
                              _______________
Total Operating Cash Flow            130.0000


Investment Cash Flow
    Non Current Assets              -100.0000 (Asset Purchase)
                              _______________
Total Investment Cash Flow          -100.0000


Financing Cash Flow
                              _______________
Total Financing Cash Flow                   0


Net Cash Flow
    Beginning Cash Balance                  0
    Net Cash Flow                     30.0000
                              _______________
Ending Cash Balance                   30.0000
                              ===============
                              _______________
Cashbook Balance                      30.0000
                              ===============
```

### Foreign currencies

An Entity with a reporting currency (`currency_id`) and `multi_currency` set can hold Accounts in other currencies. Every amount is also kept in the reporting currency, so reports add like with like. Exchange rates are stored per Entity and are never fetched from anywhere: you enter them.

A rate is the number of reporting currency units that one unit of the foreign currency is worth. The amount in the reporting currency is the foreign amount times the rate. Rates keep 10 decimal places.

```python
from decimal import Decimal
from python_accounting.models import Currency, ExchangeRate

eur = Currency(name="Euros", code="EUR", entity_id=entity.id)
session.add(eur)
session.flush()

# 1 EUR = 1.08 USD from 1 January, until a later rate starts
session.add(
    ExchangeRate(
        currency_id=eur.id,
        rate=Decimal("1.08"),
        valid_from=datetime(2024, 1, 1),
        valid_to=None,
        entity_id=entity.id,
    )
)
session.commit()
```

- **One rate per currency at a time.** Two rates for the same currency can't be in force on the same date: close the old one with `valid_to` first. A rate for the reporting currency is refused, because it is always 1.
- **The rate is fixed at posting.** A Transaction's currency is its main Account's currency. When the Transaction is posted, it takes the rate in force on its date, unless `exchange_rate` was set on it. It keeps a copy of that rate, so later changes to the rate table don't change it. With no rate in force, posting raises `MissingExchangeRateError`.
- **Allowed Accounts.** A Transaction's Line Item and tax Accounts must be in its currency or in the reporting currency. Otherwise `TransactionCurrencyError` is raised.
- **What each Ledger row keeps.** Each row keeps its amount in the Transaction's currency, the rate, and `local_amount`, the amount in the reporting currency rounded to 4 places. The hash of a converted row covers its rate and `local_amount`.
- **Opening Balances.** They work the same way. A foreign Balance takes the rate in force on its date unless `exchange_rate` is set. A monetary Balance carried forward should carry the closing rate of the previous period.
- **Account balances.** `opening_balance`, `balance_movement`, `closing_balance` and `statement` give an Account's balance in its own currency by default. With `local=True` they give it in the reporting currency.
- **Reports.** The financial statements and the ageing schedule add amounts in the reporting currency. An Entity with no reporting currency converts nothing and works as before.
- **Exchange differences on settlement.** When an Assignment clears a foreign invoice, bill or Balance with a payment at a different rate, the library posts the difference for you (IAS 21.28 and ASC 830-20-35-1).
  - It is posted when the Assignment is saved, as a Journal Entry in the reporting currency dated on the Assignment date. `assignment.exchange_difference_id` links it. The date must be in an open Reporting Period and not at its exact start, otherwise the Assignment is refused with `ExchangeDifferenceDateError`.
  - Each side is valued at its own rate, except on the Assignment that uses up the invoice or the payment: it takes what is left of that side's posted amount in the reporting currency. Once both are used up, the control Account is cleared in the reporting currency to the last decimal place.
  - The Journal Entry moves the difference between the control Account and the Entity's `exchange_differences_account_id`, which must be a Non Operating Revenue Account in the reporting currency. A credit balance on it is a gain, a debit balance a loss.
  - An Assignment whose difference has been posted can be neither changed nor deleted.
- **Closing-rate retranslation.** At a reporting date, `Retranslation` brings foreign currency monetary Accounts to their balance in their own currency times the closing rate (IAS 21.23 and 21.28, ASC 830-20-35-2).
  - The closing rate is the Exchange Rate in force on the date, unless one is given. Non-monetary Accounts stay at their historical rate.
  - Monetary Accounts are those whose type is in `[accounts.monetary]` in config.toml (Bank, Receivable, Payable, Control and the liabilities by default). An Account's `monetary` setting overrides its type.
  - Building a `Retranslation` writes nothing, so its `lines` can be reviewed first. `post` posts each difference as a Journal Entry in the reporting currency against the exchange differences Account, at the end of the reporting date.
  - Each difference is reversed at the start of the next day, so a later settlement doesn't count it again. At the last day of a Reporting Period nothing is reversed, because the next period's opening Balances carry the closing rate.
  - After a retranslation on the last day of a Reporting Period, assign next period's receipts and payments to the opening Balance carried forward at the closing rate, not to the previous period's Transaction. The Transaction is still at its own rate, so clearing it would count the retranslated difference a second time.
- **Journal Entries in the reporting currency.** A Journal Entry given `currency_id` equal to the Entity's reporting currency changes only the reporting currency balance of its main Account, which may be in any currency. Its Line Items must be on Accounts in the reporting currency. Exchange differences are posted this way. Transactions in a currency other than their Account's can be neither assigned nor cleared.

```python
entity.exchange_differences_account_id = exchange_differences.id
session.commit()

# A EUR 100 invoice at 1.10 received at 1.20: the Assignment posts a USD 10 gain.
session.add(
    Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt.id,
        assigned_id=invoice.id,
        assigned_type=invoice.__class__.__name__,
        amount=100,
        entity_id=entity.id,
    )
)
session.commit()
```

```python
from python_accounting.utils.retranslation import Retranslation

retranslation = Retranslation(session, datetime(2024, 3, 31))
for line in retranslation.lines:
    print(line.account.name, line.balance, line.closing_rate, line.local_balance, line.difference)
retranslation.post(session)
session.commit()
```

### Corrections and closed periods

A posted Transaction cannot be edited or deleted, nor can the Line Items, Tax rate or Account type behind it. Correct it by reversing it and posting the right one:

```python
reversal = invoice.reverse(session, datetime.now(), "Wrong client")
session.commit()
```

The reversal is a Journal Entry that posts the opposite of every Ledger, tax included, at the same exchange rate, and `reversal.reverses_id` links it to the original. An invoice, bill, receipt or payment is cleared against its reversal, so neither stays outstanding. Remove any Assignments first (`receipt.unassign(session)` or `invoice.unclear(session)`). A Transaction can be reversed once. A reversal cleared against its original is reversed after `reversal.unassign(session)`, or `reversal.unclear(session)` where the original paid, such as a receipt.

Closing a Reporting Period stops anything more being posted to it. Reopening one is allowed, and every change of status is kept:

```python
period.change_status(session, ReportingPeriod.Status.CLOSED, "Year end 2026")
period.change_status(session, ReportingPeriod.Status.ADJUSTING, "Audit adjustments")
session.commit()

for change in period.status_changes(session):
    print(change.created_at, change, change.reason)
```

`YearEnd` in `python_accounting.utils.year_end` closes a year: it carries the balances into the next Reporting Period and adds the profit to retained earnings. See [Closing the year](docs/year_end.md).

### Who did what

Tell the session which `User` it acts for, and the library records it:

```python
session.user = user  # saved already, usually the one signed in to your application

sale.post(session)
session.commit()
print(sale.created_by, sale.posted_by)
```

Transactions keep who recorded and who posted them, deleted records who deleted, restored and destroyed them (`recycled_by`, `restored_by` and `destroyed_by` of `record.history[-1]`), and Reporting Periods who closed or reopened them (`change.changed_by`). The application is responsible for setting the right User. It can be one loaded by another session, such as the one that signed it in, and it must belong to the session's Entity unless the session has `ignore_isolation` set. These records follow the session only: a User set on a Transaction by hand is replaced. The ids are not part of a Ledger's hash, so `verify_ledger` does not notice one changed directly in the database.

### Reports as data

Every report prints as text, and gives the same amounts as plain data for an API or a screen of your own:

```python
income_statement.to_dict()["results"]["NET_PROFIT"]  # {'label': 'Net Profit', 'amount': '100.00'}
income_statement.to_json(indent=2)
```

Amounts are strings, so that no digit is lost to a float. The sections hold the amounts as the Ledger does, debits positive and credits negative, with the Accounts behind each line and their ids; the results are as printed.

### Asyncio

`get_async_session` wraps the accounting session in SQLAlchemy's `AsyncSession`. Install `sqlalchemy[asyncio]` and an asyncio driver, and run each unit of work with `run_sync`, because posting and reporting read from the database as they go:

```python
from sqlalchemy.ext.asyncio import create_async_engine
from python_accounting.database.session import get_async_session

engine = create_async_engine("postgresql+asyncpg://example-user:example-password@example.invalid/accounting")

def net_profit(session, entity_id):  # an ordinary function, given the accounting session
    session.entity = session.get(Entity, entity_id)
    return IncomeStatement(session).to_dict()["results"]["NET_PROFIT"]["amount"]

async with get_async_session(engine) as session:
    profit = await session.run_sync(net_profit, entity_id)
```

### Rounding

Amounts are rounded half up to 4 decimal places unless their Currency has `decimal_places` set. Set it so that everything posted is an amount that can be paid:

```python
from python_accounting.utils.rounding import iso_decimal_places

currency.decimal_places = iso_decimal_places(currency.code)  # 2 for KES and EUR, 0 for JPY
session.commit()
```

Each line is rounded, then the tax on it, and the lines' taxes add up to the tax total. Amounts in the reporting currency are rounded to its own places: a Transaction's amount is converted once and shared over its lines, so a document settled in full at its own rate leaves nothing in either currency. It applies to Transactions posted from then on: those already posted keep their amounts. On an existing database, set it when no foreign currency invoice is partly paid, as the last cent of such an invoice would be worked out with the new rounding.

## Configuration

The defaults come from [config.toml](https://github.com/ekmungai/python-accounting/blob/main/python_accounting/config.toml). Override them through the `config` object before creating the engine and posting any Transactions, as the hashing settings apply to every Ledger record.

> **Import order:** configure the `config` object before importing any models or reports. Most settings are read when they are used, but the column types are fixed when the models are imported, so a later change to `amount_precision` has no effect (see below).

```python
import os

from python_accounting.config import config

config.configure_database("postgresql+psycopg2://example-user:example-password@example.invalid/accounting")
config.configure_hashing(
    salt=os.environ["PYTHON_ACCOUNTING_HASH_SALT"], chain="entity", keyed=True
)
config.configure_dates(long="%d %B %Y")

from python_accounting.models import Entity  # import models and reports after configuring
```

The default salt is a demonstration value. Every deployment is expected to set its own before posting any Transactions: generate it rather than inventing a guessable phrase, for example with `secrets.token_hex(32)` from the standard library, and keep it with the rest of the deployment's secrets, as the example does by reading it from the environment.

Unless the hashes are keyed, the salt only starts the hash chain. With `chain="entity"` it enters the hash of each Entity's first Ledger record; with `"legacy"` it also enters that of any record whose id doesn't follow a Ledger record's. Every other hash is built from the stored hash of the record before it. Those hashes show a record that was changed without recomputing them, but someone who can write to the database can change a record and recompute the hashes after it without knowing the salt.

With `keyed=True` (`keyed = true` under `[hashing]`), every hash is an HMAC keyed with the salt (#82), so recomputing any hash needs the salt, which the database doesn't hold: a change to what a record's hash covers (its date, entry type, amount, rate, Accounts, Transaction and the hash before it) fails verification however the hashes are recomputed, unless the salt is known. The hashes don't show whether a record is still there, though. A Ledger record marked deleted in the database, or an Entity's newest records removed from it, still pass `verify_ledger`; only the `is_secure` of the Transaction they belonged to fails. Keyed hashes need a salt of the deployment's own: the demonstration salt is refused with them. They are off by default so existing databases keep verifying; records verify only under the setting they were hashed with, so key existing records with `rehash_ledgers` (below). Keyed or not, the hashes show changes; they don't prevent them, so protect the database and the salt.

`chain="entity"` links each Ledger record's hash to the previous Ledger record of the same Entity, so changing a record fails its own verification, and changing its hash also fails the verification of the next Ledger record of the Entity. Each link is checked on its own, so check every Transaction to find a change. The default, `"legacy"`, keeps the hashes of earlier versions; records verify only under the setting they were hashed with, so choose it before posting. With `entity`, posting locks the Entity's row until the session commits or rolls back, so sessions posting for the same Entity at once take turns, and each Ledger record links to the one before it. On MySQL and MariaDB the lock is taken before the first record of the Entity is inserted, not just before posting, so other sessions writing records of that Entity also wait until the session ends. Under PostgreSQL's `REPEATABLE READ` or `SERIALIZABLE`, the session that waited fails with a serialization error instead; roll back and post again. Whatever the chain, recording a new Transaction also locks its Entity until the session ends, so two sessions can't give Transactions the same number. The number follows the highest one in use for its prefix and Reporting Period, such as `JN01/0007`, so numbers given by hand don't clash with later ones (#58).

To switch the chain of a database that already has Ledger records, re-hash them, as records verify only under the chain they were hashed with. `rehash_ledgers` first checks every record of every Entity under the old chain and changes nothing if any fails, listing their ids, so it can't approve a record that was changed. It doesn't commit; run it while nothing else posts:

```python
from python_accounting.config import config
from python_accounting.utils.ledger_rehash import rehash_ledgers

rehashed = rehash_ledgers(session, from_chain="legacy", to_chain="entity")
# Change only the chain: configure_hashing resets any setting it isn't given.
config.configure_hashing(
    salt=config.hashing["salt"],
    algorithm=config.hashing["algorithm"],
    chain="entity",
    keyed=config.hashing["keyed"],
)
session.commit()
```

Then set `chain = "entity"` under `[hashing]` in config.toml, leaving the other settings as they are.

New hashes are written only with a strong algorithm: `sha256` (the default), `sha384`, `sha512`, `sha3_256`, `sha3_384`, `sha3_512`, `blake2b` or `blake2s` (#70). Any other algorithm hashlib names, such as `md5` or `sha1`, can still be configured so that existing records verify, but posting, erasing a Ledger record or re-hashing to it raises `WeakHashingAlgorithmError` before anything is written. An algorithm hashlib doesn't know fails when it is configured. To leave a weak algorithm, re-hash the records with `rehash_ledgers`, which takes the old and new settings as `from_hashing` and `to_hashing`. Each holds any of `salt`, `algorithm`, `chain` and `keyed`, and the configured ones fill in the rest. The same call changes the salt:

```python
from python_accounting.config import config
from python_accounting.utils.ledger_rehash import rehash_ledgers

# The records are hashed with md5, which is still configured.
rehashed = rehash_ledgers(
    session, from_hashing={"algorithm": "md5"}, to_hashing={"algorithm": "sha256"}
)
# Change only the algorithm: configure_hashing resets any setting it isn't given.
config.configure_hashing(
    salt=config.hashing["salt"],
    algorithm="sha256",
    chain=config.hashing["chain"],
    keyed=config.hashing["keyed"],
)
session.commit()
```

Then set `algorithm = "sha256"` under `[hashing]` in config.toml.

To key the records of an existing database, re-hash them with `"keyed": True`, giving the deployment's own salt at the same time if they were hashed with the demonstration one:

```python
import os

from python_accounting.config import config
from python_accounting.utils.ledger_rehash import rehash_ledgers

salt = os.environ["PYTHON_ACCOUNTING_HASH_SALT"]
rehashed = rehash_ledgers(session, to_hashing={"salt": salt, "keyed": True})
config.configure_hashing(
    salt=salt,
    algorithm=config.hashing["algorithm"],
    chain=config.hashing["chain"],
    keyed=True,
)
session.commit()
```

Then make the setting last. If the salt stays out of config.toml, as when it comes from the environment, leave `keyed = false` and the demonstration salt in the file, and configure the salt with `keyed=True` in code before posting, as in the first example of this section. config.toml is read when `python_accounting` is imported, and `keyed = true` with the demonstration salt fails the import. If config.toml holds the deployment's own salt, set these two under `[hashing]`, leaving the other settings as they are:

```toml
salt = "your own salt, for example from secrets.token_hex(32)"
keyed = true
```

The tables have plain names such as `user` and `transaction`, which your application may use as well. On PostgreSQL and MySQL, set `schema` to keep the library's tables in a schema of their own (on MySQL, a database). Set it before importing the models, and create the schema before calling `create_all`:

```python
config.database["schema"] = "accounting"
```

Amount and quantity columns hold 19 digits, 4 of them decimals, so 15 integer digits and amounts well past one billion. For larger amounts set `amount_precision` (up to 28, the precision of Python's default Decimal context) in config.toml, or on the config object before importing the models, as the column types are fixed when they are imported. The default stays at 19 rather than 28 because sums are computed in the same 28-digit Decimal context: columns of 28 digits could produce sums that are rounded silently. The setting applies to PostgreSQL and MySQL: SQLite stores amounts as floating point, which keeps about 15 significant digits whatever the setting, so use another database for larger amounts. `create_all` does not alter existing tables, so a database created with the old 13-digit default keeps 13-digit columns until you widen them yourself:

```sql
-- PostgreSQL
ALTER TABLE assignment ALTER COLUMN amount TYPE DECIMAL(19, 4);
ALTER TABLE balance ALTER COLUMN amount TYPE DECIMAL(19, 4);
ALTER TABLE ledger ALTER COLUMN amount TYPE DECIMAL(19, 4);
ALTER TABLE line_item ALTER COLUMN quantity TYPE DECIMAL(19, 4);
ALTER TABLE line_item ALTER COLUMN amount TYPE DECIMAL(19, 4);
ALTER TABLE transaction ALTER COLUMN main_account_amount TYPE DECIMAL(19, 4);

-- MySQL and MariaDB (MODIFY restates the whole column, so keep NOT NULL)
ALTER TABLE assignment MODIFY amount DECIMAL(19, 4) NOT NULL;
ALTER TABLE balance MODIFY amount DECIMAL(19, 4) NOT NULL;
ALTER TABLE ledger MODIFY amount DECIMAL(19, 4) NOT NULL;
ALTER TABLE line_item MODIFY quantity DECIMAL(19, 4) NOT NULL;
ALTER TABLE line_item MODIFY amount DECIMAL(19, 4) NOT NULL;
ALTER TABLE transaction MODIFY main_account_amount DECIMAL(19, 4) NOT NULL;
```

```python
from python_accounting.config import config

config.database["amount_precision"] = 28

from python_accounting.models import Base  # import the models after setting it
```

Exchange rates (#66) and exchange differences add columns to existing tables. `create_all` creates the new `exchange_rate` table but does not alter tables that already exist, so add the columns yourself. Give `local_amount` the same precision as your `amount` columns. Hashes are unchanged: a row whose rate is 1 and whose `local_amount` equals its `amount` hashes exactly as before.

```sql
-- PostgreSQL
ALTER TABLE transaction ADD COLUMN exchange_rate DECIMAL(20, 10);
ALTER TABLE ledger ADD COLUMN rate DECIMAL(20, 10) NOT NULL DEFAULT 1;
ALTER TABLE ledger ADD COLUMN local_amount DECIMAL(19, 4);
UPDATE ledger SET local_amount = amount;
ALTER TABLE ledger ALTER COLUMN local_amount SET NOT NULL;
ALTER TABLE balance ADD COLUMN exchange_rate DECIMAL(20, 10) NOT NULL DEFAULT 1;
ALTER TABLE balance ADD COLUMN local_amount DECIMAL(19, 4);
UPDATE balance SET local_amount = amount;
ALTER TABLE balance ALTER COLUMN local_amount SET NOT NULL;
ALTER TABLE entity ADD COLUMN exchange_differences_account_id INTEGER REFERENCES account(id);
ALTER TABLE assignment ADD COLUMN exchange_difference_id INTEGER REFERENCES transaction(id);
ALTER TABLE account ADD COLUMN monetary BOOLEAN;

-- MySQL and MariaDB
ALTER TABLE transaction ADD COLUMN exchange_rate DECIMAL(20, 10);
ALTER TABLE ledger ADD COLUMN rate DECIMAL(20, 10) NOT NULL DEFAULT 1;
ALTER TABLE ledger ADD COLUMN local_amount DECIMAL(19, 4);
UPDATE ledger SET local_amount = amount;
ALTER TABLE ledger MODIFY local_amount DECIMAL(19, 4) NOT NULL;
ALTER TABLE balance ADD COLUMN exchange_rate DECIMAL(20, 10) NOT NULL DEFAULT 1;
ALTER TABLE balance ADD COLUMN local_amount DECIMAL(19, 4);
UPDATE balance SET local_amount = amount;
ALTER TABLE balance MODIFY local_amount DECIMAL(19, 4) NOT NULL;
ALTER TABLE entity ADD COLUMN exchange_differences_account_id INTEGER,
  ADD FOREIGN KEY (exchange_differences_account_id) REFERENCES account(id);
ALTER TABLE assignment ADD COLUMN exchange_difference_id INTEGER,
  ADD FOREIGN KEY (exchange_difference_id) REFERENCES transaction(id);
ALTER TABLE account ADD COLUMN monetary BOOLEAN;
```

Rows posted before exchange rates existed were never converted. After the update above, an Entity with a reporting currency counts any of its rows in another currency at a rate of 1. This query lists those rows, so they can be corrected with adjusting Journal Entries:

```sql
SELECT ledger.id, ledger.transaction_id
FROM ledger JOIN entity ON entity.id = ledger.entity_id
WHERE entity.currency_id IS NOT NULL AND ledger.currency_id <> entity.currency_id;
```

Reversals add a column to `transaction`, closing a year adds one to `balance`, rounding by currency adds one to `currency` and to `transaction`, recording Users adds them to `transaction` and `recycled`, and changes of a Reporting Period's status are kept in a new table, `period_status_change`, which `create_all` creates:

```sql
-- PostgreSQL
ALTER TABLE transaction ADD COLUMN reverses_id INTEGER UNIQUE REFERENCES transaction(id);

ALTER TABLE balance ADD COLUMN carried_forward BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE currency ADD COLUMN decimal_places INTEGER;
ALTER TABLE transaction ADD COLUMN decimal_places INTEGER;
ALTER TABLE transaction ADD COLUMN created_by_id INTEGER REFERENCES "user"(id);
ALTER TABLE transaction ADD COLUMN posted_by_id INTEGER REFERENCES "user"(id);
ALTER TABLE recycled ADD COLUMN recycled_by_id INTEGER REFERENCES "user"(id);
ALTER TABLE recycled ADD COLUMN restored_by_id INTEGER REFERENCES "user"(id);
ALTER TABLE recycled ADD COLUMN destroyed_by_id INTEGER REFERENCES "user"(id);

-- MySQL and MariaDB
ALTER TABLE balance ADD COLUMN carried_forward BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE currency ADD COLUMN decimal_places INTEGER;
ALTER TABLE transaction ADD COLUMN decimal_places INTEGER;
ALTER TABLE transaction
  ADD COLUMN created_by_id INTEGER, ADD FOREIGN KEY (created_by_id) REFERENCES user(id),
  ADD COLUMN posted_by_id INTEGER, ADD FOREIGN KEY (posted_by_id) REFERENCES user(id);
ALTER TABLE recycled
  ADD COLUMN recycled_by_id INTEGER, ADD FOREIGN KEY (recycled_by_id) REFERENCES user(id),
  ADD COLUMN restored_by_id INTEGER, ADD FOREIGN KEY (restored_by_id) REFERENCES user(id),
  ADD COLUMN destroyed_by_id INTEGER, ADD FOREIGN KEY (destroyed_by_id) REFERENCES user(id);
ALTER TABLE transaction ADD COLUMN reverses_id INTEGER UNIQUE,
  ADD FOREIGN KEY (reverses_id) REFERENCES transaction(id);
```

3.1 created `period_status_change` without the User who made the change. If your table comes from 3.1, add that column too:

```sql
-- PostgreSQL
ALTER TABLE period_status_change ADD COLUMN changed_by_id INTEGER REFERENCES "user"(id);

-- MySQL and MariaDB
ALTER TABLE period_status_change ADD COLUMN changed_by_id INTEGER,
  ADD FOREIGN KEY (changed_by_id) REFERENCES user(id);
```

Name the driver in PostgreSQL URLs, as SQLAlchemy takes a plain `postgresql://` URL to mean psycopg 3 rather than the psycopg2 driver of the `postgres` extra.

## Supported Databases

- MySql/MariaDb
- Postgres
- Sqlite (testing)

Continuous integration runs the tests on SQLite, MySQL, and PostgreSQL.

## Changelog

Please see [CHANGELOG](https://github.com/ekmungai/python-accounting/blob/main/CHANGELOG) for more information about recent changes.

## Contributing

Please see [CONTRIBUTING](https://github.com/ekmungai/python-accounting/blob/main/CONTRIBUTING) for more information about how to get involved.

## License

This software is distributed for free under the MIT License. Please see [LICENSE](https://github.com/ekmungai/python-accounting/blob/main/LICENSE) for more information.

