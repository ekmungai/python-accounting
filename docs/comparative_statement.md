## Comparatives
IFRS requires every amount to be shown next to that of the preceding period (IAS 1.38, IFRS 18.31). `ComparativeStatement` runs a report for both and puts them side by side.

**Parameters**:
- session (Session): The accounting session.
- report (type): The class of the report, for example `BalanceSheet`.
- start_date (datetime): The start of the current period, for a report on a period. Defaults to the start of the Reporting Period.
- end_date (datetime): The end of the current period. Defaults to today.
- comparatives (int): How many preceding periods to show. Defaults to 1.
- options: Any other argument of the report, for example `ifrs_18=True`.

**Returns** A `ComparativeStatement` with the `reports`, the current period first, and `to_dict()` and `to_json()` for its lines with an amount for each period.

An income statement, cashflow statement or statement of changes in equity for part of a year is compared with the same part of the preceding year. A balance sheet is compared with the end of the preceding year (IAS 34.20). A period from before the first Reporting Period is left out.

Each column is worked out from the Ledger with the Accounts as they are now. If an Account has moved to another Category or `statement_category`, it has moved in every column. A preceding period whose statements were published with other figures needs the restatement disclosures of IAS 1.41, and for a restated balance sheet a third column, `comparatives=2` (IAS 1.40A).

**Example**
```python
from python_accounting.reports import BalanceSheet, ComparativeStatement

print(ComparativeStatement(session, BalanceSheet, end_date=datetime(2027, 6, 30)))

                         Example Company
                          Balance Sheet

As at                                  2027-06-30      2026-12-31

Assets
    Bank                                 890.0000        640.0000
                                  _______________ _______________
Total Current Assets                     890.0000        640.0000

                                  _______________ _______________
Total Non-Current Assets                        0               0

                                  _______________ _______________
Total Assets                             890.0000        640.0000


Liabilities
                                  _______________ _______________
Total Current Liabilities                       0               0

                                  _______________ _______________
Total Non-Current Liabilities                   0               0

                                  _______________ _______________
Total Liabilities                               0               0

                                  _______________ _______________
Net Assets                               890.0000        640.0000
                                  =============== ===============

Equity
    Equity                               640.0000        500.0000
                                  _______________ _______________
Total Equity                             890.0000        640.0000
                                  =============== ===============
```
