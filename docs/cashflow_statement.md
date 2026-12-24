## Cashflow Statement
The Cashflow Statement links the Income Statement to the Balance Sheet by reconciling the performance of the Entity with changes in the balances of assets, liabilities, equity and the balances in the cashbook.

**Parameters**: 
- session (Session): The accounting session.
- start_date (datetime): The earliest transaction date for Transaction amounts to be included in the statement.
- end_date (datetime): The latest transaction date for Transaction amounts to be included in the statement.

**Returns** A `CashflowStatement` with:
- sections (StrEnum): The sections of the Cashflow Statement.
- results (StrEnum): The results of the Cashflow Statement.
- accounts (dict): The Accounts in the sections of the report, by Account category.
- balances (dict): The total balances of the Accounts in the sections of the report, by Account category.
- totals (dict): The Total balances of Accounts in the sections of the report.
- result_amounts (dict): The amounts results of the report.
- non_cash (list): The investing and financing that moved no cash, with the `debit` and `credit` Account types and the `amount`.

 
**Example**
```python

cashflow_statement = CashflowStatement(session) 

print(cashflow_statement)

               Example Company
              Cashflow Statement
 For the period: 01, Jan 2024 to 23, Feb 2024

Operating Cash Flow
    Net Profit                       100.0000
    Receivables                      -70.0000
    Taxation                          20.0000
                              _______________
Total Operating Cash Flow             50.0000


Investment Cash Flow
                              _______________
Total Investment Cash Flow                  0


Financing Cash Flow
                              _______________
Total Financing Cash Flow                   0


Net Cash Flow
    Beginning Cash Balance                  0
    Net Cash Flow                     50.0000
                              _______________
Ending Cash Balance                   50.0000
                              ===============
                              _______________
Cashbook Balance                      50.0000
                              ===============

Investing and Financing without Cash
    Non Current Asset / Payable      120.0000
```

### Movements without cash
Only movements of Bank Accounts are cash flows. Investing and financing that did not involve one is left out of the sections and listed at the end, and under `non_cash` (IAS 7.43):

- **Bought or sold on credit.** Equipment on a Supplier Bill is not a cash flow. The payment is, as investing, once it is assigned to the bill. A payment that is not assigned stays in operating, under Payables, as there is nothing to tell what it paid for. A Journal Entry assigned to the bill counts for the part of it that came from a Bank Account. What is paid within the period is not listed as without cash: only the part still owed at its end is.
- **Bought with a loan**, or a loan converted to equity: neither is a cash flow.
- **Profit and losses without cash**, such as the loss on an asset written off or interest added to a loan, are added back to net profit as Non-cash Items.
- **Moved to another type**, such as the part of a loan due within a year, moved from Non Current Liability to Current Liability. Its repayment then shows under Current Liabilities, in operating. Keep the loan in one Account if the repayment should be financing.

Exchange differences on foreign currency Bank Accounts are not cash flows either. They are taken out of the operating section and shown next to the net cash flow (IAS 7.28).