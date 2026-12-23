## Statement of Changes in Equity
The Statement of Changes in Equity shows the movement in the entity's equity over the period. Each equity and reconciliation account is listed with its opening balance, its movement in the period, and its closing balance, and the period's net profit goes into retained earnings. When the statement starts after the start of the Reporting Period, the profit earned before its start date is not yet in any equity account, so it opens the statement as a "Profit brought forward" line. The closing balance agrees with Total Equity on the Balance Sheet for the same end date.

**Parameters**: 
- session (Session): The accounting session.
- start_date (datetime): The earliest transaction date for Transaction amounts to be included in the statement.
- end_date (datetime): The latest transaction date for Transaction amounts to be included in the statement.

**Returns** A `StatementOfChangesInEquity` with:
- sections (StrEnum): The sections of the Statement of Changes in Equity.
- results (StrEnum): The results of the Statement of Changes in Equity.
- rows (list): The opening, movement and closing balances of each equity Account, presented as positive equity.
- balances (dict): The total closing balances of the Accounts in the statement, by Account category.
- totals (dict): The Total closing balance of Accounts in the statement.
- result_amounts (dict): The opening balance (including any profit brought forward), the profit brought forward, net profit for the period, and closing balance.

 
**Example**
```python

statement = StatementOfChangesInEquity(session)

print(statement)

                               Example Company                               
                        Statement of Changes in Equity                       
                 For the period: 01, Jan 2024 to 23, Feb 2024                

                                      Opening        Movement         Closing
    Capital                                 0        500.0000        500.0000
    Net profit for the period                        100.0000                
                                                              _______________
    Total Equity                            0        600.0000        600.0000
                                                              ===============
```
