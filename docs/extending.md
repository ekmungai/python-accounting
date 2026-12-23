## Building your own module
The library leaves fixed assets, inventory costing, leases and the like to your application. [`examples/fixed_assets.py`](https://github.com/ekmungai/python-accounting/blob/main/examples/fixed_assets.py) is a fixed asset register that shows how to add one. It is not installed with the library: copy it and change it.

```python
machine = FixedAsset(
    name="Machine",
    available_from=datetime(2027, 1, 10),
    cost=1000,
    residual_value=100,
    useful_life=36,  # months
    asset_account_id=machines.id,
    depreciation_account_id=accumulated_depreciation.id,
    expense_account_id=depreciation_expense.id,
    entity_id=entity.id,
)
session.add(machine)
session.flush()

depreciate(session, datetime(2027, 1, 31))  # posts what is due for every asset
register(session, datetime(2027, 1, 31))    # cost, depreciation and carrying amount
session.commit()
```

What it relies on, and a module of yours can too:

- **Models.** Subclass `IsolatingMixin` and `Recyclable` for records that belong to an Entity and can be deleted and restored. The session calls their `validate(session)` before saving them. `create_all` and `schema_upgrade` include their tables, once your module is imported.
- **Posting.** Post Journal Entries, so that the reports, reversals and Ledger verification need no change, and leave the commit to the caller.
- **Amounts.** Work out what was posted from the Ledger rather than storing it twice. The register stays right when a Journal Entry is reversed.
- **Cash flow.** Post the proceeds of a sale and its gain or loss against the asset Account, as `dispose` does. The cashflow statement then shows all the proceeds as investing.
