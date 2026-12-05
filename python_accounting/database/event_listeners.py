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
from datetime import datetime, timezone

from sqlalchemy import event, orm, and_

from python_accounting.models import (
    Base,
    Entity,
    Recyclable,
    Transaction,
    Account,
    Ledger,
    ReportingPeriod,
)
from python_accounting.mixins import IsolatingMixin
from python_accounting.exceptions import MissingEntityError


def _filter_options(execute_state, option) -> bool:
    return (
        not execute_state.is_column_load
        and not execute_state.is_relationship_load
        and not execute_state.execution_options.get(option, False)
        and not execute_state.session.info.get(option, False)
    )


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
        # Loader criteria only apply to SELECT-like statements. Core DML
        # (Update, Delete) carries no column_descriptions, and adding the
        # criteria to it would both crash on the entity filter below and
        # produce a multi-table DELETE SQLite cannot execute, so DML is
        # skipped here entirely.
        if not hasattr(execute_state.statement, "column_descriptions"):
            return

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

        # Entity filter: only SELECT-like statements carry
        # column_descriptions (DML is skipped at the top of this method).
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
        # assigned (the hash input includes the row id), and the hash
        # UPDATEs are emitted in the same flush and transaction, so no
        # other transaction ever sees a NULL hash.
        #
        # New Ledgers are hashed here, and dirty Ledgers are
        # rehashed: the hash covers updated_at and the soft-delete
        # state, so a legitimate update, delete, restore, or destroy
        # must recompute it or is_secure would fail on untouched
        # data. (A hard erase is not a dirty Ledger; it re-links its
        # successors explicitly in SessionOverridesMixin.erase.)
        #
        # Each affected Entity's chain is rehashed from its earliest
        # changed row: a hash takes its predecessor's hash as input,
        # so changing one row's hash invalidates every successor's
        # hash, and the whole tail must be rehashed for the chain to
        # stay verifiable.
        # pylint: disable=unused-argument
        ledgers = [
            model
            for model in list(self.new) + list(self.dirty)
            if isinstance(model, Ledger)
        ]
        if not ledgers:
            return
        connection = self.connection()
        earliest = {}
        for ledger in ledgers:
            earliest[ledger.entity_id] = min(
                earliest.get(ledger.entity_id, ledger.id), ledger.id
            )
        for entity_id, start_id in earliest.items():
            Ledger.rehash_from(connection, entity_id, start_id)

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
    event.listen(session_class, "before_flush", EventListenersMixin._validate_model)
    event.listen(
        session_class, "before_flush", EventListenersMixin._refresh_updated_at
    )
    event.listen(session_class, "after_flush", EventListenersMixin._set_ledger_hashes)
