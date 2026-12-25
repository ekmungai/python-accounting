# tests/test_year_end.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""Closing a Reporting Period carries its balances into the next one."""

import threading
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import event, select

from python_accounting.database.session import get_session
from python_accounting.exceptions import (
    CarriedForwardBalanceError,
    ClosedReportingPeriodError,
    YearEndError,
)
from python_accounting.models import (
    Account,
    Assignment,
    Balance,
    Currency,
    Entity,
    ExchangeRate,
    LineItem,
    ReportingPeriod,
)
from python_accounting.reports import (
    AgingSchedule,
    BalanceSheet,
    CashflowStatement,
    IncomeStatement,
    StatementOfChangesInEquity,
    TrialBalance,
)
from python_accounting.transactions import (
    CashSale,
    ClientInvoice,
    ClientReceipt,
    JournalEntry,
    SupplierBill,
)
from python_accounting.utils.year_end import YearEnd

Status = ReportingPeriod.Status
THIS_YEAR = datetime.now().year
LAST_YEAR = THIS_YEAR - 1


@pytest.fixture
def periods(session, entity):
    """Last year's Reporting Period, open for adjustments, and the current one."""
    current = entity.reporting_period
    current.period_count = 2
    session.flush()
    previous = ReportingPeriod(
        calendar_year=LAST_YEAR,
        period_count=1,
        status=Status.OPEN,
        entity_id=entity.id,
    )
    current.status = Status.ADJUSTING
    session.flush()
    session.add(previous)
    session.commit()
    return previous, current


@pytest.fixture
def accounts(session, entity, currency, periods):
    """The Accounts posted to, by name."""
    assert periods
    kinds = Account.AccountType
    records = {
        name: Account(
            name=name,
            account_type=kind,
            currency_id=currency.id,
            entity_id=entity.id,
        )
        for name, kind in {
            "bank": kinds.BANK,
            "client": kinds.RECEIVABLE,
            "supplier": kinds.PAYABLE,
            "capital": kinds.EQUITY,
            "earnings": kinds.EQUITY,
            "sales": kinds.OPERATING_REVENUE,
            "costs": kinds.DIRECT_EXPENSE,
        }.items()
    }
    session.add_all(records.values())
    session.commit()
    return records


@pytest.fixture
def books(session, periods, accounts, post_document):
    """Last year: capital 500, sales of 300 of which 200 unpaid, and costs of 120."""
    previous, current = periods
    date = datetime(LAST_YEAR, 6, 1)
    documents = {
        "capital": post_document(
            JournalEntry, accounts["capital"], accounts["bank"], date, "500"
        ),
        "sale": post_document(CashSale, accounts["bank"], accounts["sales"], date, "100"),
        "invoice": post_document(
            ClientInvoice, accounts["client"], accounts["sales"], date, "200"
        ),
        "bill": post_document(
            SupplierBill, accounts["supplier"], accounts["costs"], date, "120"
        ),
    }
    previous.status = Status.ADJUSTING
    session.flush()
    current.status = Status.OPEN
    session.commit()
    return documents


def _openings(session, accounts, year=THIS_YEAR, local=False) -> dict:
    return {
        name: account.opening_balance(session, year, local=local)
        for name, account in accounts.items()
        if account.opening_balance(session, year, local=local) != 0
    }


CARRIED = {
    "bank": Decimal(600),
    "client": Decimal(200),
    "supplier": Decimal(-120),
    "capital": Decimal(-500),
    "earnings": Decimal(-180),
}


def test_the_balances_are_carried_forward(session, periods, accounts, books):
    """Balance sheet Accounts with their totals, and the profit in retained earnings."""
    assert books
    year_end = YearEnd(session, LAST_YEAR, accounts["earnings"].id)
    assert year_end.net_profit == Decimal(180)
    assert {
        line.account.id: line.local_amount for line in year_end.balances
    } == {accounts[name].id: amount for name, amount in CARRIED.items()}
    assert not _openings(session, accounts)
    assert periods[0].status == Status.ADJUSTING

    balances = year_end.close(session, "Year end")
    session.commit()

    assert _openings(session, accounts) == CARRIED
    assert all(balance.carried_forward for balance in balances)
    assert periods[0].status == Status.CLOSED
    assert periods[0].status_changes(session)[-1].reason == "Year end"
    opening = Balance.opening_trial_balance(session, THIS_YEAR)
    assert opening["debits"] == opening["credits"] == Decimal(800)


def test_the_reports_of_both_years(session, accounts, books):
    """Last year's do not change, and this year's start from them."""
    assert books
    end = datetime(LAST_YEAR, 12, 31)
    before = [
        str(report(session, end_date=end))
        for report in (BalanceSheet, IncomeStatement, TrialBalance, StatementOfChangesInEquity)
    ]
    YearEnd(session, LAST_YEAR, accounts["earnings"].id).close(session)
    session.commit()
    assert before == [
        str(report(session, end_date=end))
        for report in (BalanceSheet, IncomeStatement, TrialBalance, StatementOfChangesInEquity)
    ]

    sheet = BalanceSheet(session)
    assert sheet.result_amounts["TOTAL_EQUITY"] == Decimal(680)
    assert sheet.result_amounts["NET_ASSETS"] == Decimal(680)
    assert IncomeStatement(session).result_amounts["NET_PROFIT"] == 0
    trial = TrialBalance(session)
    assert trial.result_amounts["DEBIT"] == trial.result_amounts["CREDIT"]
    equity = StatementOfChangesInEquity(session)
    assert equity.result_amounts["OPENING_BALANCE"] == Decimal(680)
    assert equity.result_amounts["CLOSING_BALANCE"] == Decimal(680)
    cash = CashflowStatement(session).result_amounts
    assert cash["END_CASH_BALANCE"] == cash["CASHBOOK_BALANCE"] == Decimal(600)


def test_an_open_invoice_is_cleared_in_the_new_year(
    session, accounts, books, post_document
):
    """It is listed once, though its amount is in the opening Balance as well."""
    YearEnd(session, LAST_YEAR, accounts["earnings"].id).close(session)
    session.commit()
    schedule = accounts["client"].statement(session, None, None, True)
    assert schedule["transactions"] == [books["invoice"]]
    assert schedule["uncleared_amount"] == Decimal(200)
    assert sum(AgingSchedule(session, Account.AccountType.RECEIVABLE).balances.values()) == 200

    receipt = post_document(
        ClientReceipt, accounts["client"], accounts["bank"], datetime.now(), "200"
    )
    receipt.bulk_assign(session)
    session.commit()
    assert books["invoice"].cleared(session) == Decimal(200)
    assert accounts["client"].closing_balance(session) == 0
    assert not accounts["client"].statement(session, None, None, True)["transactions"]


def test_an_open_item_entered_as_a_balance(session, entity, periods, accounts):
    """It stays outstanding until it is cleared, however many years have been closed."""
    for account, side in (
        (accounts["client"], Balance.BalanceType.DEBIT),
        (accounts["capital"], Balance.BalanceType.CREDIT),
    ):
        item = Balance(
            transaction_date=datetime(LAST_YEAR - 1, 12, 1),
            transaction_type=Balance.BalanceTransactions.CLIENT_INVOICE,
            amount=Decimal(70),
            balance_type=side,
            account_id=account.id,
            entity_id=entity.id,
        )
        session.add(item)
        session.flush()
        item.reporting_period_id = periods[0].id
    session.commit()
    YearEnd(session, LAST_YEAR, accounts["earnings"].id).close(session)
    session.commit()

    schedule = accounts["client"].statement(session, None, None, True)
    assert schedule["uncleared_amount"] == Decimal(70)
    assert [row.carried_forward for row in schedule["transactions"]] == [False]


def test_a_carried_balance_is_fixed(session, accounts, books, post_document):
    """It is a total: it cannot be cleared, changed or deleted."""
    assert books
    YearEnd(session, LAST_YEAR, accounts["earnings"].id).close(session)
    session.commit()
    balance = session.scalars(
        select(Balance).where(Balance.account_id == accounts["client"].id)
    ).one()

    with pytest.raises(CarriedForwardBalanceError):
        session.delete(balance)
    balance.local_amount = Decimal(1)
    with pytest.raises(CarriedForwardBalanceError):
        session.commit()
    session.rollback()

    receipt = post_document(
        ClientReceipt, accounts["client"], accounts["bank"], datetime.now(), "200"
    )
    assignment = Assignment(
        assignment_date=datetime.now(),
        transaction_id=receipt.id,
        assigned_id=balance.id,
        assigned_type="Balance",
        entity_id=receipt.entity_id,
        amount=Decimal(200),
    )
    with pytest.raises(CarriedForwardBalanceError):
        session.add(assignment)
        session.flush()


def test_closing_again_after_a_correction(session, periods, accounts, books, post_document):
    """The Balances carried forward before are replaced."""
    assert books
    year_end = YearEnd(session, LAST_YEAR, accounts["earnings"].id)
    year_end.close(session)
    session.commit()
    date = datetime(LAST_YEAR, 12, 31, 12)
    with pytest.raises(ClosedReportingPeriodError):
        post_document(JournalEntry, accounts["supplier"], accounts["costs"], date, "30")
    session.rollback()
    with pytest.raises(YearEndError, match="closed already"):
        year_end.close(session)

    periods[0].change_status(session, Status.ADJUSTING, "Audit adjustment")
    post_document(JournalEntry, accounts["supplier"], accounts["costs"], date, "30")
    year_end.close(session)
    session.commit()

    assert year_end.net_profit == Decimal(150)
    assert _openings(session, accounts) == {
        **CARRIED,
        "supplier": Decimal(-150),
        "earnings": Decimal(-150),
    }


def test_foreign_currency_balances(
    session, entity, currency, periods, accounts, post_document
):
    """Both amounts are carried, though no rate turns the one into the other."""
    entity.currency_id = currency.id
    entity.multi_currency = True
    euro = Currency(name="Euro", code="EUR", entity_id=entity.id)
    session.add(euro)
    session.flush()
    accounts["foreign"] = Account(
        name="EUR Client",
        account_type=Account.AccountType.RECEIVABLE,
        currency_id=euro.id,
        entity_id=entity.id,
    )
    rates = [
        ExchangeRate(
            currency_id=euro.id,
            rate=Decimal(rate),
            valid_from=datetime(LAST_YEAR, month, 1),
            entity_id=entity.id,
        )
        for month, rate in ((1, "1.1"), (7, "1.3"))
    ]
    session.add_all([accounts["foreign"], *rates])
    session.commit()
    for month, amount in ((2, "33.33"), (8, "1234567.89")):
        post_document(
            ClientInvoice,
            accounts["foreign"],
            accounts["sales"],
            datetime(LAST_YEAR, month, 5),
            amount,
        )
    # Only the reporting currency balance of the Account is left
    accounts["settled"] = Account(
        name="EUR Settled",
        account_type=Account.AccountType.RECEIVABLE,
        currency_id=euro.id,
        entity_id=entity.id,
    )
    session.add(accounts["settled"])
    session.flush()
    difference = JournalEntry(
        narration="Exchange difference",
        transaction_date=datetime(LAST_YEAR, 9, 1),
        account_id=accounts["settled"].id,
        currency_id=currency.id,
        credited=True,
        entity_id=entity.id,
    )
    line = LineItem(
        narration="Loss",
        account_id=accounts["costs"].id,
        amount=Decimal("4.56"),
        entity_id=entity.id,
    )
    session.add_all([difference, line])
    session.flush()
    difference.line_items.add(line)
    session.flush()
    difference.post(session)
    periods[0].status = Status.ADJUSTING
    session.commit()

    end = datetime(LAST_YEAR, 12, 31)
    closing = {
        (name, local): account.closing_balance(session, end, local=local)
        for name, account in accounts.items()
        for local in (True, False)
        if name in ("foreign", "settled")
    }
    YearEnd(session, LAST_YEAR, accounts["earnings"].id).close(session)
    session.commit()

    assert closing["foreign", True] == Decimal("1604974.92")
    assert closing["settled", True] == Decimal("-4.56") and not closing["settled", False]
    for (name, local), amount in closing.items():
        assert accounts[name].opening_balance(session, THIS_YEAR, local=local) == amount
    assert BalanceSheet(session).result_amounts["TOTAL_EQUITY"] == Decimal("1604970.36")


def test_drafts_are_listed(session, accounts, books, periods):
    """They are left out of the balances and cannot be posted afterwards."""
    assert books and periods
    draft = JournalEntry(
        narration="Forgotten",
        transaction_date=datetime(LAST_YEAR, 12, 31, 23, 59, 59),
        account_id=accounts["bank"].id,
        entity_id=accounts["bank"].entity_id,
    )
    session.add(draft)
    session.commit()
    year_end = YearEnd(session, LAST_YEAR, accounts["earnings"].id)
    assert year_end.drafts(session) == [draft]
    assert str(year_end) == f"Closing of {periods[0]}: 5 Accounts"


def test_what_cannot_be_closed(session, entity, periods, accounts, books):
    """A missing year, the current one, a wrong Account and hand-made opening Balances."""
    assert books
    earnings = accounts["earnings"].id
    for year in (LAST_YEAR - 1, THIS_YEAR):
        with pytest.raises(YearEndError, match="no Reporting Period"):
            YearEnd(session, year, earnings)
    with pytest.raises(YearEndError, match="Equity Account"):
        YearEnd(session, LAST_YEAR, accounts["bank"].id)

    manual = Balance(
        transaction_date=datetime(LAST_YEAR, 12, 31),
        transaction_type=Balance.BalanceTransactions.JOURNAL_ENTRY,
        amount=Decimal(600),
        balance_type=Balance.BalanceType.DEBIT,
        account_id=accounts["bank"].id,
        entity_id=entity.id,
    )
    session.add(manual)
    session.commit()
    with pytest.raises(YearEndError, match="entered by hand"):
        YearEnd(session, LAST_YEAR, earnings).close(session)
    session.delete(manual)

    earlier = ReportingPeriod(
        calendar_year=LAST_YEAR - 1,
        period_count=3,
        status=Status.ADJUSTING,
        entity_id=entity.id,
    )
    session.add(earlier)
    session.commit()
    with pytest.raises(YearEndError, match="has to be closed before"):
        YearEnd(session, LAST_YEAR, earnings).close(session)
    earlier.status = Status.CLOSED
    periods[1].status = Status.CLOSED
    session.commit()
    with pytest.raises(YearEndError, match="is closed already"):
        YearEnd(session, LAST_YEAR, earnings).close(session)


def test_opening_balances_that_do_not_balance(session, entity, periods, accounts):
    """The difference would be carried forward for good, so it is refused."""
    balance = Balance(
        transaction_date=datetime(LAST_YEAR, 1, 1) - timedelta(days=1),
        transaction_type=Balance.BalanceTransactions.JOURNAL_ENTRY,
        amount=Decimal(25),
        balance_type=Balance.BalanceType.DEBIT,
        account_id=accounts["bank"].id,
        entity_id=entity.id,
    )
    session.add(balance)
    session.flush()
    balance.reporting_period_id = periods[0].id
    session.commit()
    with pytest.raises(YearEndError, match="differ by 25"):
        YearEnd(session, LAST_YEAR, accounts["earnings"].id)


def test_retained_earnings_in_another_currency(session, entity, periods, accounts):
    """The profit is in the reporting currency, so its Account is too."""
    assert periods
    euro = Currency(name="Euro", code="EUR", entity_id=entity.id)
    session.add(euro)
    session.flush()
    entity.currency_id = euro.id
    session.commit()
    with pytest.raises(YearEndError, match="reporting currency"):
        YearEnd(session, LAST_YEAR, accounts["earnings"].id)


def test_a_carried_balance_is_only_made_by_closing(session, entity, periods, accounts):
    """One made or marked by hand would be a total nobody worked out."""
    record = Balance(
        transaction_date=datetime(LAST_YEAR, 1, 1) - timedelta(days=1),
        transaction_type=ClientInvoice(
            account_id=accounts["client"].id, entity_id=entity.id
        ).transaction_type,
        amount=Decimal(100),
        balance_type=Balance.BalanceType.DEBIT,
        carried_forward=True,
        account_id=accounts["client"].id,
        reporting_period_id=periods[1].id,
        entity_id=entity.id,
    )
    session.add(record)
    with pytest.raises(CarriedForwardBalanceError):
        session.commit()
    session.rollback()

    record = Balance(
        transaction_date=datetime(LAST_YEAR, 1, 1) - timedelta(days=1),
        transaction_type=ClientInvoice(
            account_id=accounts["client"].id, entity_id=entity.id
        ).transaction_type,
        amount=Decimal(100),
        balance_type=Balance.BalanceType.DEBIT,
        account_id=accounts["client"].id,
        entity_id=entity.id,
    )
    session.add(record)
    session.commit()
    record.carried_forward = True
    with pytest.raises(CarriedForwardBalanceError):
        session.commit()


def test_a_replaced_carried_balance_cannot_be_restored(
    session, periods, accounts, books
):
    """Restored, it would count on top of the Balances that replaced it."""
    assert books
    year_end = YearEnd(session, LAST_YEAR, accounts["earnings"].id)
    replaced = year_end.close(session)
    session.commit()
    periods[0].change_status(session, Status.ADJUSTING, "Audit adjustment")
    year_end.close(session)
    session.commit()

    with pytest.raises(CarriedForwardBalanceError):
        session.restore(replaced[0])
    session.rollback()
    assert _openings(session, accounts) == CARRIED


def test_nothing_is_posted_to_a_period_while_it_is_closed(
    engine, session, entity, periods, accounts, books
):
    """Another session's posting waits for the closing, and is then refused."""
    if engine.dialect.name == "sqlite":
        pytest.skip("SQLite has no row locks: one connection writes at a time")
    assert books
    YearEnd(session, LAST_YEAR, accounts["earnings"].id).close(session)  # not committed
    ids = {name: account.id for name, account in accounts.items()}
    outcome = {}

    def post_late_entry():
        try:
            with get_session(engine, entity_id=entity.id) as other:
                entry = JournalEntry(
                    narration="Late entry",
                    transaction_date=datetime(LAST_YEAR, 12, 30),
                    account_id=ids["supplier"],
                    entity_id=entity.id,
                )
                other.add(entry)
                other.flush()
                line = LineItem(
                    narration="Late line",
                    account_id=ids["costs"],
                    amount=Decimal(30),
                    entity_id=entity.id,
                )
                other.add(line)
                other.flush()
                entry.line_items.add(line)
                other.flush()
                entry.post(other)
                other.commit()
                outcome["result"] = "posted"
        except ClosedReportingPeriodError:
            outcome["result"] = "refused"

    thread = threading.Thread(target=post_late_entry)
    thread.start()
    thread.join(3)
    assert thread.is_alive(), "the posting did not wait for the closing"
    session.commit()
    thread.join(30)

    assert outcome == {"result": "refused"}
    assert periods[0].status == Status.CLOSED
    assert _openings(session, accounts) == CARRIED


def test_a_closing_waits_for_a_posting_under_way(
    engine, session, entity, periods, accounts, books
):
    """A posting not yet committed is in the balances carried forward."""
    if engine.dialect.name == "sqlite":
        pytest.skip("SQLite has no row locks: one connection writes at a time")
    assert books and periods
    earnings_id = accounts["earnings"].id
    entry = JournalEntry(
        narration="Late entry",
        transaction_date=datetime(LAST_YEAR, 12, 30),
        account_id=accounts["supplier"].id,
        entity_id=entity.id,
    )
    session.add(entry)
    session.flush()
    line = LineItem(
        narration="Late line",
        account_id=accounts["costs"].id,
        amount=Decimal(30),
        entity_id=entity.id,
    )
    session.add(line)
    session.flush()
    entry.line_items.add(line)
    session.flush()
    entry.post(session)  # not committed
    outcome = {}

    def close_the_year():
        with get_session(engine, entity_id=entity.id) as other:
            year_end = YearEnd(other, LAST_YEAR, earnings_id)
            other.rollback()  # a new transaction, so the balances are read after the wait
            year_end.close(other)
            other.commit()
            outcome["net_profit"] = year_end.net_profit

    thread = threading.Thread(target=close_the_year)
    thread.start()
    thread.join(3)
    assert thread.is_alive(), "the closing did not wait for the posting"
    session.commit()
    thread.join(30)

    assert outcome == {"net_profit": Decimal(150)}
    session.expire_all()
    assert _openings(session, accounts) == {
        **CARRIED,
        "supplier": Decimal(-150),
        "earnings": Decimal(-150),
    }


def test_grouped_closing_balances_match_per_account_with_foreign_currency(
    session, entity, currency, periods, accounts, books
):
    """Grouped closing balances match Account.closing_balance, including foreign currency."""
    assert books and periods
    entity.currency_id = currency.id
    entity.multi_currency = True
    foreign = Currency(name="Euro", code="EUR", entity_id=entity.id)
    session.add(foreign)
    session.flush()
    rate = ExchangeRate(
        currency_id=foreign.id,
        entity_id=entity.id,
        rate=Decimal("1.25"),
        valid_from=datetime(LAST_YEAR, 1, 1),
    )
    eur_bank = Account(
        name="eur_bank",
        account_type=Account.AccountType.BANK,
        currency_id=foreign.id,
        entity_id=entity.id,
    )
    session.add_all([rate, eur_bank])
    session.flush()
    entry = JournalEntry(
        narration="EUR deposit",
        transaction_date=datetime(LAST_YEAR, 7, 1),
        account_id=eur_bank.id,
        currency_id=foreign.id,
        entity_id=entity.id,
    )
    session.add(entry)
    session.flush()
    line = LineItem(
        narration="EUR capital",
        account_id=accounts["capital"].id,
        amount=Decimal(100),
        entity_id=entity.id,
    )
    session.add(line)
    session.flush()
    entry.line_items.add(line)
    session.flush()
    entry.post(session)
    session.commit()

    year_end = YearEnd(session, LAST_YEAR, accounts["earnings"].id)
    by_id = {line.account.id: line for line in year_end.balances}
    bs_types = [Account.AccountType[kind.name] for kind in BalanceSheet.Accounts]
    bs_accounts = session.scalars(
        select(Account)
        .where(Account.entity_id == entity.id)
        .where(Account.account_type.in_(bs_types))
    ).all()
    for account in bs_accounts:
        expected_native = Decimal(account.closing_balance(session, year_end.end_date))
        expected_local = Decimal(
            account.closing_balance(session, year_end.end_date, local=True)
        )
        if account.id == accounts["earnings"].id:
            expected_native -= year_end.net_profit
            expected_local -= year_end.net_profit
        if expected_native == 0 and expected_local == 0:
            assert account.id not in by_id
        else:
            assert by_id[account.id].amount == expected_native
            assert by_id[account.id].local_amount == expected_local


def test_grouped_closing_balances_match_entity_without_reporting_currency(session):
    """Entities without a reporting currency carry native amounts as local_amount too."""
    entity = Entity(name="No Reporting Currency", year_start=1)
    session.add(entity)
    session.flush()
    session.entity = entity
    usd = Currency(name="US Dollar", code="USD", entity_id=entity.id)
    curr = entity.reporting_period
    curr.period_count = 2
    curr.status = Status.ADJUSTING
    session.flush()
    prev = ReportingPeriod(
        calendar_year=LAST_YEAR,
        period_count=1,
        status=Status.OPEN,
        entity_id=entity.id,
    )
    session.add_all([usd, prev])
    session.flush()
    bank = Account(
        name="cash",
        account_type=Account.AccountType.BANK,
        currency_id=usd.id,
        entity_id=entity.id,
    )
    equity = Account(
        name="equity",
        account_type=Account.AccountType.EQUITY,
        currency_id=usd.id,
        entity_id=entity.id,
    )
    session.add_all([bank, equity])
    session.flush()
    entry = JournalEntry(
        narration="Seed",
        transaction_date=datetime(LAST_YEAR, 3, 1),
        account_id=equity.id,
        currency_id=usd.id,
        entity_id=entity.id,
    )
    session.add(entry)
    session.flush()
    line = LineItem(
        narration="Deposit",
        account_id=bank.id,
        amount=Decimal(250),
        entity_id=entity.id,
    )
    session.add(line)
    session.flush()
    entry.line_items.add(line)
    session.flush()
    entry.post(session)
    prev.status = Status.ADJUSTING
    session.flush()
    curr.status = Status.OPEN
    session.commit()

    year_end = YearEnd(session, LAST_YEAR, equity.id)
    by_id = {row.account.id: row for row in year_end.balances}
    for acct in (bank, equity):
        expected = Decimal(acct.closing_balance(session, year_end.end_date))
        assert by_id[acct.id].amount == expected
        assert by_id[acct.id].local_amount == expected


def test_year_end_statement_count_does_not_scale_with_accounts(
    engine, session, entity, currency, periods, accounts, books, post_document
):
    """
    Working the balances out takes the same number of SQL statements however many
    Accounts have one. Closing adds only what it takes to write each one's Balance.
    """
    assert books
    previous, current = periods
    earnings_id = accounts["earnings"].id

    def count_statements(fn):
        count = 0

        def listener(_conn, _cursor, _stmt, _params, _ctx, _many):
            nonlocal count
            count += 1

        event.listen(engine, "before_cursor_execute", listener)
        try:
            result = fn()
        finally:
            event.remove(engine, "before_cursor_execute", listener)
        return count, result

    base_build, base_year_end = count_statements(
        lambda: YearEnd(session, LAST_YEAR, earnings_id)
    )
    base_close, _ = count_statements(lambda: base_year_end.close(session))
    session.rollback()

    # 15 more Accounts, each with a balance of its own to carry forward.
    current.status = Status.ADJUSTING
    session.flush()
    previous.status = Status.OPEN
    session.commit()
    extra = 15
    for idx in range(extra):
        account = Account(
            name=f"extra_bank_{idx}",
            account_type=Account.AccountType.BANK,
            currency_id=currency.id,
            entity_id=entity.id,
        )
        session.add(account)
        session.commit()
        post_document(
            JournalEntry,
            accounts["capital"],
            account,
            datetime(LAST_YEAR, 6, 1),
            str(10 + idx),
        )
    previous.status = Status.ADJUSTING
    session.flush()
    current.status = Status.OPEN
    session.commit()

    wide_build, wide_year_end = count_statements(
        lambda: YearEnd(session, LAST_YEAR, earnings_id)
    )
    wide_close, carried = count_statements(lambda: wide_year_end.close(session))

    assert len(carried) == len(CARRIED) + extra
    assert wide_build == base_build
    # Each Balance is validated and inserted on its own. One Account at a time, the
    # balances alone took about 18 statements for each Account.
    assert wide_close - base_close <= 6 * extra
