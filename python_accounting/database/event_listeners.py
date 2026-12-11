# database/event_listeners.py
# Copyright (C) 2024 - 2028 the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
This mixin provides logic for handling events in sqlalchemy's orm lifecycle
that are relevant to accounting.

"""
from datetime import datetime

from sqlalchemy import event, orm, and_, update, inspect

from python_accounting.models import (
    Entity,
    Recyclable,
    Transaction,
    Account,
    Ledger,
    ReportingPeriod,
)
from python_accounting.mixins import IsolatingMixin
from python_accounting.exceptions import MissingEntityError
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


# pylint: disable=too-few-public-methods
class EventListenersMixin:
    """
    Event Listeners class.

    The session listeners are registered on the accounting session class by
    `register_listeners`, so that other sessions in the same application are not affected.
    """

    def _add_filtering_criteria(  # pylint: disable=no-self-argument
        execute_state,
    ) -> None:
        # Recycling filter
        if _filter_options(execute_state, "include_deleted"):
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
        if (
            _filter_options(execute_state, "ignore_isolation")
            and execute_state.statement.column_descriptions[0]["type"] is not Entity
        ):
            session_entity_id = execute_state.session.entity.id
            execute_state.statement = execute_state.statement.options(
                orm.with_loader_criteria(
                    IsolatingMixin,
                    lambda cls: cls.entity_id == session_entity_id,
                    include_aliases=True,
                )
            )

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
                self.entity = self.get(Entity, object_.entity_id)

        if (
            self.entity.reporting_period is None
            or self.entity.reporting_period.calendar_year
            != ReportingPeriod.date_year(datetime.today(), self.entity)
        ):
            self._set_reporting_period()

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

    @event.listens_for(Ledger, "after_insert")
    def _set_ledger_hash(  # pylint: disable=no-self-argument
        mapper, connection, target
    ):
        connection.execute(
            update(Ledger)
            .where(Ledger.id == target.id)
            .values(hash=target.get_hash(connection, locking=True))
        )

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
        for model in list(self.new) + list(self.dirty):
            if hasattr(model, "validate"):
                model.validate(self)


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
    # The Entity locks come first: validation numbers new Transactions under them.
    event.listen(session_class, "before_flush", EventListenersMixin._lock_entities)
    event.listen(session_class, "before_flush", EventListenersMixin._validate_model)
