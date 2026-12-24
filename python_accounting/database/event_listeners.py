# database/event_listeners.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
This mixin provides logic for handling events in sqlalchemy's orm lifecycle
that are relevant to accounting.

"""
from datetime import datetime, timezone

from sqlalchemy import event, orm, and_, false, inspect, select, insert, update

from python_accounting.models import (
    Base,
    Entity,
    Recyclable,
    Transaction,
    Account,
    Assignment,
    Balance,
    Ledger,
    LineItem,
    PeriodStatusChange,
    ReportingPeriod,
)
from python_accounting.mixins import IsolatingMixin
from python_accounting.exceptions import (
    CrossEntityWriteError,
    MissingEntityError,
    MissingSessionEntityError,
)
from python_accounting.database.session_overrides import check_write_isolation
from python_accounting.models.ledger import check_writable_hashing
from python_accounting.config import config


def _filter_options(execute_state, option) -> bool:
    return (
        not execute_state.is_column_load
        and not execute_state.is_relationship_load
        and not execute_state.execution_options.get(option, False)
        and not execute_state.session.info.get(option, False)
    )


def _locks_before_every_insert(session) -> bool:
    # MySQL and MariaDB take a shared lock on the parent row when checking a foreign key.
    return session.get_bind().dialect.name in ("mysql", "mariadb")


# Records whose validation reads the Reporting Period, and the Line Items that bring a
# Transaction into the session with them.
_PERIOD_RECORDS = (Transaction, LineItem, Assignment, Balance)

# Session info key, set while the current Reporting Period is being moved.
_SETTING_PERIOD = "setting_reporting_period"


# pylint: disable=too-few-public-methods
class EventListenersMixin:
    """
    Event Listeners class.

    The session listeners are registered on the accounting session class by
    `register_listeners`, so that other sessions in the same application are not affected.
    That boundary now covers the hash assignment and the timestamp
    refresh as well: both are session events on AccountingSession only,
    so a plain SQLAlchemy Session inserting a Ledger gets no hash and
    no `updated_at` refresh. (The `created_at` / `updated_at` column
    defaults are mapping-level, not listeners, so a plain Session
    still gets creation timestamps from them.)
    """

    def _add_filtering_criteria(  # pylint: disable=no-self-argument
        execute_state,
    ) -> None:
        # Bulk UPDATE and DELETE through the session keep the Entity
        # filter below, so they can only change the session Entity's
        # rows. They skip only the soft-delete (recycling) filter:
        # deleted_at lives on the recyclable table, so adding that
        # filter would produce a multi-table DELETE SQLite cannot
        # execute, and bulk DML therefore also changes soft-deleted
        # rows of the session's Entity. DML carries no
        # column_descriptions; its target is in entity_description.
        # Loader criteria only apply to ORM statements: DML on a table,
        # such as update(Account.__table__), is not filtered, as a
        # select of a table is not. A bulk DELETE of a joined-table
        # model deletes the model's own row only, leaving its
        # recyclable row.
        is_dml = execute_state.is_update or execute_state.is_delete
        if not is_dml and not hasattr(
            execute_state.statement, "column_descriptions"
        ):
            return

        # Recycling filter (SELECT-like statements only, see above)
        if not is_dml and _filter_options(execute_state, "include_deleted"):
            execute_state.statement = execute_state.statement.options(
                orm.with_loader_criteria(
                    Recyclable,
                    lambda cls: and_(
                        cls.deleted_at == None,  # pylint: disable=singleton-comparison
                        cls.destroyed_at  # pylint: disable=singleton-comparison
                        == None,
                    ),
                    execute_state,
                    include_aliases=True,
                )
            )

        # Entity filter
        if is_dml:
            target = execute_state.statement.entity_description.get("type")
        else:
            target = execute_state.statement.column_descriptions[0]["type"]
        if _filter_options(execute_state, "ignore_isolation"):
            entity = getattr(execute_state.session, "entity", None)
            if entity is None and target is not Entity:
                raise MissingSessionEntityError
            if target is not Entity:
                session_entity_id = entity.id
            else:
                # An Entity can be selected before the session has one, or once the session's
                # own is detached, so that the application can choose it. Other models in the
                # same statement are filtered all the same, and match nothing until then.
                identity = None if entity is None else inspect(entity).identity
                session_entity_id = identity[0] if identity else None
            execute_state.statement = execute_state.statement.options(
                orm.with_loader_criteria(
                    IsolatingMixin,
                    (
                        (lambda cls: false())
                        if session_entity_id is None
                        else (lambda cls: cls.entity_id == session_entity_id)
                    ),
                    include_aliases=True,
                    # Selecting an Entity, the criteria are for the other models in the
                    # statement. Passed on, they would also confine what the Entity's
                    # relationships load later, its Reporting Period and Currency, to the
                    # session Entity of the moment: nothing, before the session has one.
                    propagate_to_loaders=target is not Entity,
                )
            )

    def _year_has_changed(self) -> bool:
        # Whether the session Entity's current Reporting Period is of an earlier year. Read
        # from the database, as loading an attribute of the Entity can flush the session.
        entity, period = Entity.__table__, ReportingPeriod.__table__
        with self.no_autoflush:
            current = self.execute(
                select(entity.c.year_start, period.c.calendar_year)
                .join_from(entity, period, entity.c.reporting_period_id == period.c.id)
                .where(entity.c.id == inspect(self.entity).identity[0])
                .execution_options(ignore_isolation=True, include_deleted=True)
            ).first()
        return current is None or current.calendar_year != ReportingPeriod.date_year(
            datetime.today(), current
        )

    def _check_write_isolation(self, _, __) -> None:
        # Write-side isolation: an edit to another Entity's record
        # must not flush just because the record was loaded while the
        # session was bound to that Entity, or with ignore_isolation
        # reads. New records are checked when they are added; this
        # covers edits, and records whose entity_id was changed.
        for model in list(self.new):
            check_write_isolation(self, model)
        for model in list(self.dirty) + list(self.deleted):
            check_write_isolation(self, model, require_bound=True)
            # Stealing a record by reassigning its entity_id into the
            # session Entity is a write to the other Entity's books:
            # compare against the value loaded from the database.
            if (
                isinstance(model, IsolatingMixin)
                and model.id is not None
                and not self.info.get("ignore_isolation")
            ):
                original = self._stored_entity_id(model)
                if original is not None and original != self.entity.id:
                    raise CrossEntityWriteError(self.entity.id, original)

    def _stored_entity_id(self, model) -> int | None:
        # The entity_id a record was stored with, if it has been changed since. An unchanged
        # entity_id is the stored one, which check_write_isolation has already compared, so
        # most edits need no query. A changed one comes from the attribute's history when it
        # was loaded before the change, and only otherwise from the database.
        history = inspect(model).attrs.entity_id.history
        if not history.has_changes():
            return None
        if history.deleted and history.deleted[0] is not None:
            return history.deleted[0]
        table = model.__table__
        with self.no_autoflush:
            return self.execute(
                select(table.c.entity_id)
                .where(table.c.id == model.id)
                .execution_options(ignore_isolation=True, include_deleted=True)
            ).scalar()

    def _set_session_entity(self, object_) -> None:
        # An Entity added in a transaction that was rolled back is transient again, and its
        # Reporting Period is gone, so the next record added chooses the Entity afresh.
        if getattr(self, "entity", None) is not None and inspect(self.entity).transient:
            self.entity = None
        if not hasattr(self, "entity") or self.entity is None:
            if isinstance(object_, Entity):
                self.entity = object_
            elif object_.entity_id is None:
                raise MissingEntityError
            else:
                # The record added can't be flushed until the session has its Entity.
                with self.no_autoflush:
                    self.entity = self.get(Entity, object_.entity_id)

        if self.info.get(_SETTING_PERIOD):
            return

        # The record added is already pending, so any flush here would validate it. One that
        # needs the new Reporting Period would be checked against the previous year, so it
        # is kept out of the session until the new period is there.
        hold_back = isinstance(object_, _PERIOD_RECORDS) and self._year_has_changed()
        check_write_isolation(self, object_)

        if (
            not hold_back
            and self.entity.reporting_period is not None
            and self.entity.reporting_period.calendar_year
            == ReportingPeriod.date_year(datetime.today(), self.entity)
        ):
            return

        self.info[_SETTING_PERIOD] = True
        try:
            if hold_back:
                self.expunge(object_)
            self._set_reporting_period()
            if hold_back:
                self.add(object_)
        finally:
            self.info[_SETTING_PERIOD] = False

    def _set_object_index(self, object_) -> None:
        if (isinstance(object_, (Account, Transaction))) and object_.id is None:
            object_.session_index = (
                len(
                    [
                        t
                        for t in self.new
                        if isinstance(t, Transaction)
                        and t.transaction_type == object_.transaction_type
                    ]
                )
                if isinstance(object_, Transaction)
                else len(
                    [
                        a
                        for a in self.new
                        if isinstance(a, Account)
                        and a.account_type == object_.account_type
                    ]
                )
            )

    def _refresh_updated_at(self, _, __) -> None:
        # Session-scoped replacement for the old mapper-global
        # before_update listener in models/base.py: only objects the
        # accounting session is flushing get a refreshed timestamp.
        # A column onupdate is not enough: for models that inherit
        # from Recyclable, `updated_at` is on the recyclable table,
        # which is not updated when only the model's own columns
        # change.
        for model in list(self.dirty):
            if isinstance(model, Base):
                model.updated_at = datetime.now(timezone.utc)

    def _set_ledger_hashes(self, flush_context) -> None:
        # Session-scoped replacement for the old mapper-global
        # Ledger after_insert listener: the hash is computed in
        # after_flush, where the INSERTs have run and the row ids are
        # assigned, and the hash UPDATEs are emitted in the same flush
        # and transaction, so no other transaction ever sees a NULL
        # hash. Ledgers are hashed in id order so each row's
        # predecessor hash is already stored when its own hash is
        # computed. The predecessor's id is stored alongside the
        # hash, so the verification walk follows the recorded link.
        # Only new Ledgers are hashed here: a posted Ledger keeps
        # its hash, and an edit through the library fails
        # verification instead of being re-signed.
        # pylint: disable=unused-argument
        ledgers = [model for model in self.new if isinstance(model, Ledger)]
        if not ledgers:
            return
        # Normally refused before the flush already; this covers Ledgers added during it.
        check_writable_hashing()
        connection = self.connection()
        for ledger in sorted(ledgers, key=lambda row: row.id):
            # The predecessor is read with a locking read (#56), so
            # under the entity chain it is the latest committed
            # record whatever this transaction's snapshot; its id is
            # stored alongside the hash from that same read.
            previous = ledger.get_predecessor(connection, locking=True)
            connection.execute(
                update(Ledger)
                .where(Ledger.id == ledger.id)
                .values(
                    hash=ledger.get_hash(connection, previous=previous),
                    previous_hash_id=previous.id if previous else None,
                )
            )

    def _record_status_changes(self, _) -> None:
        # Recorded once the flush has saved the new status, in the same database
        # transaction, so there is a record exactly when the status changed.
        for period in self.dirty:
            if not isinstance(period, ReportingPeriod):
                continue
            history = inspect(period).attrs.status.history
            if history.deleted:
                self.connection().execute(
                    insert(PeriodStatusChange.__table__).values(
                        reporting_period_id=period.id,
                        entity_id=period.entity_id,
                        from_status=history.deleted[0],
                        to_status=period.status,
                        # pylint: disable-next=protected-access
                        reason=period._status_reason,
                        changed_by_id=self.user_id,
                    )
                )

    def _check_hashing_algorithm(self, _, __) -> None:
        # New Ledger records are hashed after the flush (_set_ledger_hashes). A weak algorithm
        # is refused here, before anything is written, rather than mid-flush (#70), and so are
        # keyed hashes with a salt that protects nothing, such as the demonstration one (#82),
        # however the settings were set.
        if any(isinstance(model, Ledger) for model in self.new):
            check_writable_hashing()

    def _lock_entities(self, _, __) -> None:
        # Numbering: a new Transaction is numbered from the highest number its Entity has used
        # (Transaction._transaction_no). Two sessions numbering at once would both pick the same
        # one (#58), so the Entity of every Transaction about to be numbered is locked first,
        # whatever the hash chain. This listener runs before validation, which numbers them.
        #
        # Hashing: with the entity chain, a Ledger record hashes from the previous Ledger record of
        # its Entity. Two sessions posting for the same Entity at once would each miss the other's
        # uncommitted records, so their hashes would link to the wrong predecessors. Before any new
        # Ledger record is inserted (and its id allocated), each of their Entities' rows is locked
        # until the transaction ends, so posting for an Entity is serialised.
        #
        # The lock is a no-op UPDATE rather than SELECT ... FOR UPDATE: under PostgreSQL's
        # REPEATABLE READ and SERIALIZABLE, a session that waited for another to commit then
        # fails with a serialization error instead of hashing from its older snapshot.
        #
        # On MySQL, inserting any record of an Entity takes a shared lock on the Entity's row
        # (InnoDB's foreign key check), held until the transaction ends. Two sessions holding it
        # would deadlock when both then asked for the exclusive lock to post, so there the lock
        # is taken before the first record of the Entity is inserted, not just before a Ledger.
        entity_ids = {
            model.entity_id
            for model in list(self.new) + list(self.dirty)
            if isinstance(model, Transaction)
            and not model.transaction_no
            and model.entity_id is not None
        }
        if config.hashing.get("chain", "legacy") == "entity":
            every_insert = _locks_before_every_insert(self)
            entity_ids |= {
                model.entity_id
                for model in self.new
                if (isinstance(model, Ledger) or every_insert)
                and isinstance(model, IsolatingMixin)
                and model.entity_id is not None
            }
        if not entity_ids:
            return
        connection = self.connection()
        table = Entity.__table__
        for entity_id in sorted(entity_ids):  # a fixed order, so two sessions can't deadlock
            connection.execute(
                update(table).where(table.c.id == entity_id).values(name=table.c.name)
            )

    def _validate_model(self, _, __) -> None:
        # Whether a Transaction is posted is asked once per flush, however many of its
        # Line Items are validated.
        self.info["posted_transactions"] = {}
        try:
            for model in list(self.new) + list(self.dirty):
                if hasattr(model, "validate"):
                    model.validate(self)
        finally:
            self.info.pop("posted_transactions", None)


def register_listeners(session_class) -> None:
    """
    Registers the accounting session listeners on the given session class only.

    Args:
        session_class: The accounting session class.

    Returns:
        None
    """
    # pylint: disable=protected-access
    event.listen(
        session_class, "do_orm_execute", EventListenersMixin._add_filtering_criteria
    )
    event.listen(
        session_class, "transient_to_pending", EventListenersMixin._set_session_entity
    )
    event.listen(
        session_class, "transient_to_pending", EventListenersMixin._set_object_index
    )
    event.listen(
        session_class, "detached_to_persistent", EventListenersMixin._set_session_entity
    )
    # Write isolation first: a cross-Entity write is refused before
    # any hashing check, lock, validation or timestamp touches it.
    event.listen(
        session_class, "before_flush", EventListenersMixin._check_write_isolation
    )
    event.listen(
        session_class, "before_flush", EventListenersMixin._check_hashing_algorithm
    )
    # The Entity locks come next: validation numbers new Transactions under them.
    event.listen(session_class, "before_flush", EventListenersMixin._lock_entities)
    event.listen(session_class, "before_flush", EventListenersMixin._validate_model)
    event.listen(
        session_class, "before_flush", EventListenersMixin._refresh_updated_at
    )
    event.listen(session_class, "after_flush", EventListenersMixin._set_ledger_hashes)
    event.listen(
        session_class, "after_flush", EventListenersMixin._record_status_changes
    )
