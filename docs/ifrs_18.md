## Statements under IFRS 18
IFRS 18 replaces IAS 1 for years starting on or after 1 January 2027. It puts income and expenses in five categories, operating, investing, financing, income taxes and discontinued operations, and requires operating profit and profit before financing and income taxes as subtotals.

Give each income or expense Account that is not operating its category. An Account without one is operating:

```python
interest = Account(
    name="Loan Interest",
    account_type=Account.AccountType.OTHER_EXPENSE,
    statement_category=Account.StatementCategory.FINANCING,
    currency_id=currency.id,
    entity_id=entity.id,
)
```

| Category | Typical Accounts, unless investing or lending is the Entity's main business |
|---|---|
| `INVESTING` | Interest on bank deposits, dividends, rent and value changes of investment property, share of the profit of associates |
| `FINANCING` | Interest on loans and leases |
| `INCOME_TAXES` | Current and deferred income tax |
| `DISCONTINUED_OPERATIONS` | The result of a business sold or held for sale (IFRS 5) |
| `OPERATING` | Everything else, including depreciation and the sale of equipment |

The category only decides where an Account is presented, so it can be set or changed after posting. Exchange differences belong with the item they come from (IFRS 18.B65), but the library posts them all to one Account, which has one category.

### Statement of Profit or Loss
**Parameters**:
- session (Session): The accounting session.
- start_date (datetime): The earliest transaction date for Transaction amounts to be included in the statement.
- end_date (datetime): The latest transaction date for Transaction amounts to be included in the statement.

**Returns** A `StatementOfProfitOrLoss`. Its results are `GROSS_PROFIT`, `OPERATING_PROFIT`, `PROFIT_BEFORE_FINANCING_AND_TAXES`, `PROFIT_BEFORE_TAXES`, `CONTINUING_PROFIT` and `PROFIT`.

**Example**
```python
from python_accounting.reports import StatementOfProfitOrLoss

print(StatementOfProfitOrLoss(session))

               Example Company
         Statement of Profit or Loss
 For the period: 01, Jan 2027 to 23, Dec 2027

Operating
    Operating Revenue               1000.0000
    Cost of Sales                   -400.0000
                              _______________
Gross Profit                         600.0000


    Overhead Expense                -100.0000
                              _______________
Operating Profit                     500.0000


Investing
    Interest Received                 20.0000
                              _______________
Profit before Financing and Taxes    520.0000


Financing
    Loan Interest                    -50.0000
                              _______________
Profit before Income Taxes           470.0000


Income Taxes
    Income Tax                       -90.0000
                              _______________
Profit                               380.0000
                              ===============
```

### Statement of Comprehensive Income
Other comprehensive income is posted to Equity Accounts of its own, with one of two categories: `OCI_NOT_RECLASSIFIED`, for example a revaluation surplus, or `OCI_RECLASSIFIED`, for example a cash flow hedge reserve. `StatementOfComprehensiveIncome` adds their movement to profit. Transfers to other Equity Accounts are left out, as they are not income.

```python
from python_accounting.reports import StatementOfComprehensiveIncome

print(StatementOfComprehensiveIncome(session))

               Example Company
      Statement of Comprehensive Income
 For the period: 01, Jan 2027 to 23, Dec 2027
                              _______________
Profit                               380.0000


Items not to be Reclassified to Profit or Loss
    Revaluation Surplus              200.0000

Items that may be Reclassified to Profit or Loss
                              _______________
Other Comprehensive Income           200.0000

                              _______________
Total Comprehensive Income           580.0000
                              ===============
```

### Cashflow Statement
`CashflowStatement(session, ifrs_18=True)` follows IAS 7 as IFRS 18 amends it. It starts from operating profit, interest and dividends received are investing, interest paid is financing, and income taxes are a line of the operating section. That line is the income tax expense of the period. Tax that is still owed is in the movement of the liability it was accrued to, so the two lines together are the tax paid (IAS 7.35); posted straight against the bank, the line is the tax paid. Interest that was accrued to a Current Liability Account and paid later is shown as operating when it is paid; to have it as financing, accrue it to a Payable Account and assign the payment.

### IFRS for SMEs and US GAAP
IFRS 18 does not change them. The third edition of the IFRS for SMEs, for years starting on or after 1 January 2027, has no substantive amendments to the statements of financial position and comprehensive income. Use the `IncomeStatement`, the `StatementOfComprehensiveIncome`, and the `CashflowStatement` without `ifrs_18`.
