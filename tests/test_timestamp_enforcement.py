"""Timestamps are timezone-aware UTC, never NULL, and refreshed on Core paths (H5, L1).

SQLite drops the timezone on storage, so a value read back from the
database is naive: the "UTC" property of a stored value is checked
by comparing its wall time against UTC now, while the
timezone-aware property is checked on the Python-side value before
the round trip.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select, text, update

from python_accounting.models import (
    Account,
    Balance,
    Entity,
    Ledger,
    LineItem,
    Recyclable,
    ReportingPeriod,
    Transaction,
    User,
)
from python_accounting.transactions import CashSale
from python_accounting.utils.reporting_period_repair import find, repair

YEAR = datetime.now().year
FROZEN = datetime(2020, 1, 1)


def _utc_wall_time_within(value, seconds=10):
    """A stored (naive) value is within `seconds` of UTC now."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    return abs((value - now).total_seconds()) < seconds


def _set_updated_at(session, row_id, value):
    session.connection().execute(
        update(Recyclable.__table__)
        .where(Recyclable.__table__.c.id == row_id)
        .values(updated_at=value)
    )
    session.commit()


def test_core_insert_omitting_timestamps_stores_non_null_utc(
    session, entity
):
    """A direct SQL insert that omits both timestamps gets the server default.

    The insert is raw textual SQL, not SQLAlchemy's `insert()`: the
    Python-side column default fires for `insert()` constructs, so
    only a raw insert proves the server default. Before this fix
    the raw insert stored NULL in both columns.
    """
    connection = session.connection()
    connection.execute(
        text(
            'INSERT INTO "user" (name, email, entity_id) '
            "VALUES (:name, :email, :entity_id)"
        ),
        {
            "name": "Timestamp",
            "email": "ts@example.com",
            "entity_id": entity.id,
        },
    )
    session.commit()
    # The connection above is closed by the commit; re-acquire it.
    row = session.connection().execute(
        select(User.__table__.c.created_at, User.__table__.c.updated_at).where(
            User.__table__.c.email == "ts@example.com"
        )
    ).first()
    assert row.created_at is not None
    assert row.updated_at is not None
    assert _utc_wall_time_within(row.created_at)
    assert _utc_wall_time_within(row.updated_at)


def test_orm_timestamps_are_aware_utc(session, entity):
    """The Python-side defaults are timezone-aware UTC."""
    user = User(name="Aware", email="aware@example.com", entity_id=entity.id)
    session.add(user)
    session.flush()
    assert user.created_at.tzinfo is timezone.utc
    assert user.updated_at.tzinfo is timezone.utc
    session.commit()
    # SQLite drops the timezone on storage; the wall time stays UTC.
    session.expire(user)
    assert user.created_at.tzinfo is None
    assert _utc_wall_time_within(user.created_at)
    assert _utc_wall_time_within(user.updated_at)


def test_explicit_naive_or_non_utc_timestamp_rejected():
    """An explicit timestamp at construction must be aware UTC."""
    with pytest.raises(ValueError, match="must be a timezone-aware UTC"):
        Entity(name="Naive", created_at=datetime.now())
    with pytest.raises(ValueError, match="must be a timezone-aware UTC"):
        Entity(
            name="Non-UTC",
            created_at=datetime.now(timezone(timedelta(hours=5))),
        )
    with pytest.raises(ValueError, match="must be a timezone-aware UTC"):
        Entity(name="Naive updated", updated_at=datetime.now())
    # Aware UTC is accepted.
    Entity(name="UTC", created_at=datetime.now(timezone.utc))


def _accounts(session, currency, entity):
    bank = Account(
        name="Bank",
        account_type=Account.AccountType.BANK,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    sales = Account(
        name="Sales",
        account_type=Account.AccountType.OPERATING_REVENUE,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add_all([bank, sales])
    session.flush()
    return bank, sales


def _post_cash_sale(session, bank, sales, amount="100"):
    document = CashSale(
        narration="Timestamp sale",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=bank.entity_id,
    )
    session.add(document)
    session.flush()
    line = LineItem(
        narration="Timestamp line",
        account_id=sales.id,
        amount=Decimal(amount),
        entity_id=bank.entity_id,
    )
    session.add(line)
    session.flush()
    document.line_items.add(line)
    session.flush()
    document.post(session)
    return document


def test_core_hash_update_refreshes_successor_updated_at(
    session, entity, currency
):
    """The Ledger tail rehash refreshes updated_at on Core-written rows.

    Only the changed Ledger is ORM-dirty, so its successors'
    updated_at can only advance via the Core refresh in the tail
    rehash.
    """
    bank, sales = _accounts(session, currency, entity)
    documents = [
        _post_cash_sale(session, bank, sales, amount) for amount in ("100", "200")
    ]
    session.commit()
    ledgers = session.scalars(
        select(Ledger)
        .where(Ledger.entity_id == entity.id)
        .order_by(Ledger.id)
        .execution_options(ignore_isolation=True)
    ).all()
    assert len(ledgers) == 4
    successor = ledgers[2]
    _set_updated_at(session, successor.id, FROZEN)

    ledgers[0].amount = Decimal("123.0000")
    session.commit()

    session.expire_all()
    refreshed = session.get(Ledger, successor.id)
    assert refreshed.updated_at > FROZEN
    assert _utc_wall_time_within(refreshed.updated_at)
    for document in documents:
        assert document.is_secure(session)


def _account(session, entity, currency, account_type, name):
    account = Account(
        name=name,
        account_type=account_type,
        currency_id=currency.id,
        entity_id=entity.id,
    )
    session.add(account)
    session.flush()
    return account


def _balance(session, entity, account, **attributes):
    balance = Balance(
        transaction_date=datetime(YEAR - 2, 12, 1),
        transaction_type=Transaction.TransactionType.JOURNAL_ENTRY,
        amount=50,
        balance_type=Balance.BalanceType.DEBIT,
        account_id=account.id,
        entity_id=entity.id,
        **attributes,
    )
    session.add(balance)
    session.commit()
    return balance


def _rollover(session, entity, freeze_today):
    """Roll the Entity over the way earlier versions did."""
    freeze_today(YEAR - 1, 8, 15)
    session.connection().execute(
        update(ReportingPeriod.__table__)
        .where(ReportingPeriod.__table__.c.id == entity.reporting_period_id)
        .values(calendar_year=YEAR - 1)
    )
    entity.year_start = 7
    session.commit()
    running = entity.reporting_period
    running.status = ReportingPeriod.Status.ADJUSTING
    session.commit()
    early = ReportingPeriod(
        calendar_year=YEAR,
        period_count=running.period_count + 1,
        entity_id=entity.id,
    )
    session.add(early)
    session.commit()
    entity.reporting_period_id = early.id
    session.commit()
    freeze_today(YEAR, 8, 15)
    return running, early


def test_repair_write_refreshes_updated_at(
    session, entity, currency, freeze_today
):
    """A repair that moves a Balance and reopens a period refreshes both."""
    bank = _account(session, entity, currency, Account.AccountType.BANK, "Bank")
    running, early = _rollover(session, entity, freeze_today)
    balance = _balance(session, entity, bank)
    assert balance.reporting_period_id == early.id
    freeze_today(YEAR, 3, 15)
    _set_updated_at(session, balance.id, FROZEN)
    _set_updated_at(session, running.id, FROZEN)

    findings = find(session)
    assert len(findings.periods) == 1
    assert len(findings.balances) == 1
    assert repair(session, findings) == 2
    # Explicit commit: repair no longer commits the session.
    session.commit()

    session.expire_all()
    assert session.get(Balance, balance.id).updated_at > FROZEN
    assert _utc_wall_time_within(
        session.get(Balance, balance.id).updated_at
    )
    assert session.get(ReportingPeriod, running.id).updated_at > FROZEN
    assert session.get(ReportingPeriod, running.id).status == (
        ReportingPeriod.Status.OPEN
    )
