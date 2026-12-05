"""Ledger hashing and timestamp refresh are AccountingSession-scoped (H2, M5).

The mapper-global Ledger after_insert hash listener and the Base
before_update timestamp listener fired for any session, including a
plain SQLAlchemy Session, contradicting the module docstring. Both
now live as session events on AccountingSession only.

Deviation from the plan's test wording, recorded: the plan says a
plain Session gets "no timestamps". Creation timestamps still come
from the column defaults, which are mapping-level rather than
listeners, so a plain Session insert does get created_at/updated_at
set. What it does not get is the listener behaviour: no hash, and no
updated_at refresh on update. The tests assert that boundary.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import insert, select, update as core_update
from sqlalchemy.orm import Session

from python_accounting.models import (
    Account,
    Balance,
    Ledger,
    LineItem,
    Recyclable,
)
from python_accounting.transactions import CashSale


def _post_cash_sale(session, bank, sales, amount="100"):
    document = CashSale(
        narration="Scope sale",
        transaction_date=datetime.now(),
        account_id=bank.id,
        entity_id=bank.entity_id,
    )
    session.add(document)
    session.flush()
    line = LineItem(
        narration="Scope line",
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


def test_accounting_session_hashes_in_the_same_flush(
    session, entity, currency
):
    """An AccountingSession sets the hash in the flush that creates the row."""
    bank, sales = _accounts(session, currency, entity)
    document = _post_cash_sale(session, bank, sales)
    session.flush()

    ledgers = session.scalars(
        select(Ledger).where(Ledger.transaction_id == document.id)
    ).all()
    assert len(ledgers) == 2
    for ledger in ledgers:
        session.expire(ledger)
        assert ledger.hash is not None
        assert ledger.hash == ledger.get_hash(session.connection())
    assert document.is_secure(session)
    session.rollback()


def test_plain_session_gets_no_hash(session, engine, entity, currency):
    """A plain Session inserting a Ledger gets no hash."""
    bank, sales = _accounts(session, currency, entity)
    document = _post_cash_sale(session, bank, sales)
    session.commit()
    transaction_id = document.id

    plain = Session(bind=engine)
    ledger = Ledger(
        transaction_id=transaction_id,
        currency_id=currency.id,
        transaction_date=datetime.now(),
        entity_id=entity.id,
        entry_type=Balance.BalanceType.DEBIT,
        post_account_id=bank.id,
        folio_account_id=sales.id,
        amount=Decimal("5"),
    )
    plain.add(ledger)
    plain.commit()
    ledger_id = ledger.id
    plain.close()

    stored = session.get(Ledger, ledger_id)
    assert stored.hash is None
    assert stored.previous_hash_id is None


def test_plain_session_gets_no_updated_at_refresh(
    session, entity, currency
):
    """A plain Session updating a row does not refresh updated_at."""
    bank, sales = _accounts(session, currency, entity)
    document = _post_cash_sale(session, bank, sales)
    session.commit()
    ledger = session.scalars(
        select(Ledger).where(Ledger.transaction_id == document.id)
    ).first()
    ledger_id = ledger.id
    frozen = datetime(2020, 1, 1, 12, 0, 0)
    # Core update: the session listeners do not run on it.
    session.connection().execute(
        core_update(Recyclable.__table__)
        .where(Recyclable.__table__.c.id == ledger_id)
        .values(updated_at=frozen)
    )
    session.commit()

    plain = Session(bind=session.get_bind())
    stored = plain.get(Ledger, ledger_id)
    stored.amount = Decimal("42")
    plain.commit()
    plain.close()

    session.expire_all()
    assert session.get(Ledger, ledger_id).updated_at == frozen


def test_core_insert_through_accounting_session_leaves_hash_null(
    session, entity, currency
):
    """A Core insert through an AccountingSession bypasses the hash hook."""
    bank, sales = _accounts(session, currency, entity)
    document = _post_cash_sale(session, bank, sales)
    session.commit()
    connection = session.connection()

    recyclable_id = connection.execute(
        insert(Recyclable.__table__)
        .values(recycled_type="Ledger")
        .returning(Recyclable.__table__.c.id)
    ).scalar_one()
    connection.execute(
        insert(Ledger.__table__).values(
            id=recyclable_id,
            transaction_id=document.id,
            currency_id=currency.id,
            transaction_date=datetime.now(),
            entity_id=entity.id,
            entry_type=Balance.BalanceType.DEBIT,
            post_account_id=bank.id,
            folio_account_id=sales.id,
            amount=Decimal("7"),
        )
    )
    session.commit()

    stored = session.get(Ledger, recyclable_id)
    assert stored.hash is None
    assert stored.previous_hash_id is None
    # The never-hashed row is indistinguishable from tampering to the
    # per-transaction check; the verification walk (fix/verify-ledger)
    # flags it explicitly as a NULL hash.
    assert not document.is_secure(session)
