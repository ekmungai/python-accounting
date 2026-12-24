### Closing the year

Closing a Reporting Period carries the closing balance of every balance sheet Account into the next period, adds the year's profit to retained earnings, and stops anything more being posted to the closed year. No closing entry is posted, so last year's reports stay as they were.

The next Reporting Period must exist. The library opens it with the first record added to a session once the new year has begun.

```python
from python_accounting.models import ReportingPeriod
from python_accounting.utils.year_end import YearEnd

# Building it changes nothing, so the figures can be reviewed first
year_end = YearEnd(session, 2026, retained_earnings.id)
print(year_end.net_profit)
for line in year_end.balances:
    print(line.account.name, line.local_amount)  # debits are positive
print(year_end.drafts(session))  # not posted, and cannot be once the year is closed

year_end.close(session, "Year end 2026")
session.commit()
```

If a year has foreign currency Accounts, post the `Retranslation` at its last day before closing it.

Invoices, bills, receipts and payments that are still outstanding need no new entry. The originals stay open, and are cleared in the new year as usual. The Balances carried forward are Account totals, marked `carried_forward`: they are left out of the schedules, and cannot be cleared, changed or deleted.

To correct a closed year, reopen it, post the correction as a Journal Entry and close it again. The Balances carried forward before are replaced:

```python
year_end.period.change_status(
    session, ReportingPeriod.Status.ADJUSTING, "Audit adjustments"
)
# ... post the correcting Journal Entries, dated in 2026
year_end.close(session, "Final figures")
session.commit()
```

While a year is being closed, nothing else is posted to it: a posting another session has under way is waited for and included, and a later one waits and is then refused. Where the database's isolation level is REPEATABLE READ, as is MySQL's default, commit or roll back before calling `close`, so that the balances are read after that wait.

Close years in order. If the new year already has opening Balances that were entered by hand, delete them first, as they would count twice.
