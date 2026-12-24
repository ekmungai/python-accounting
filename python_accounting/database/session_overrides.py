# database/session_overrides.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
This mixin overrides some of sqlalchemy session's in built methods to provide
accounting specific behavior. It also provides custom methods specific to accounting.

"""

from datetime import datetime, timezone
from sqlalchemy import select, update, inspect
from sqlalchemy.orm import Mapped

from python_accounting.models import Recycled, Entity, Assignment, Ledger, User
from python_accounting.models.ledger import check_writable_hashing
from python_accounting.models.assignment import PENDING_EXCHANGE_DIFFERENCES
from python_accounting.mixins import IsolatingMixin
from python_accounting.exceptions import (
    CrossEntityWriteError,
    SessionEntityError,
    SessionUserEntityError,
    UnsavedUserError,
)


def check_write_isolation(
    session, instance, entity_itself: bool = False, require_bound: bool = False
) -> None:
    """
    Refuse a write to a record of an Entity other than the session's.

    Isolation confined queries to the session Entity, but a session
    bound to one Entity could still add, edit, delete, restore,
    destroy or erase another Entity's records. Every write path
    checks here first. A session with no Entity yet adopts one from
    the first record added, as before, and a session with
    ignore_isolation set is deliberate cross-Entity administration
    and is left alone, as its queries are. Creating a new Entity is
    always allowed; its records are refused until the session is
    switched to it.

    Args:
        session (Session): The accounting session doing the write.
        instance (`DeclarativeBase`): The record being written.

    Raises:
        CrossEntityWriteError: If the record belongs to another Entity.
    """
    if session.info.get("ignore_isolation"):
        return
    session_entity = getattr(session, "entity", None)
    if session_entity is None:
        if require_bound:
            raise CrossEntityWriteError(None, getattr(instance, "entity_id", None))
        return
    # The id comes from the identity key, so an Entity expired by a commit is not loaded
    # again on every flush. A pending Entity has no id yet, and nothing to compare.
    identity = inspect(session_entity).identity
    if identity is None:
        return
    session_entity_id = identity[0]
    if isinstance(instance, Entity):
        # Adding or editing an Entity is not checked here: creating
        # one while bound to another is how a second Entity starts,
        # and the creation flush leaves it dirty with its new id.
        # Deleting, restoring, destroying or erasing an Entity is
        # checked, through entity_itself.
        if not entity_itself:
            return
        with session.no_autoflush:
            record_entity_id = instance.id
    elif isinstance(instance, IsolatingMixin):
        with session.no_autoflush:
            record_entity_id = instance.entity_id
        if record_entity_id is None:
            related = instance.__dict__.get("entity")
            record_entity_id = related.id if related is not None else None
    else:
        return
    if record_entity_id is not None and record_entity_id != session_entity_id:
        raise CrossEntityWriteError(session_entity_id, record_entity_id)


class SessionOverridesMixin:
    """
    Session overrides class.
    """

    user: User | None = None
    """
    (`User`, optional): The User the session acts for. Set it to have the Transactions that
    are recorded and posted, the records deleted and the Reporting Periods whose status
    changes carry the User's id. The User can have been loaded by another session, such as
    the one that signed it in. It must belong to the session's Entity, unless
    `ignore_isolation` is set on the session.
    """

    @property
    def user_id(self) -> int | None:
        """
        The id of the User the session acts for, None if it has none.

        Raises:
            UnsavedUserError: If the User is not saved yet.
            SessionUserEntityError: If the User belongs to another Entity than the session's.
        """
        if self.user is None:
            return None
        # From the identity key: the User may be detached and expired, when loading its
        # id would fail.
        state = inspect(self.user)
        if state.identity is None:
            raise UnsavedUserError
        user_id = state.identity[0]
        self._check_user_entity(state, user_id)
        return user_id

    def _check_user_entity(self, state, user_id) -> None:
        entity = getattr(self, "entity", None)
        identity = None if entity is None else inspect(entity).identity
        if identity is None or self.info.get("ignore_isolation"):
            return
        checked = (user_id, identity[0])
        if self.info.get("checked_user") == checked:
            return
        entity_id = state.dict.get("entity_id")
        if entity_id is None:
            table = User.__table__
            with self.no_autoflush:
                entity_id = self.connection().execute(
                    select(table.c.entity_id).where(table.c.id == user_id)
                ).scalar()
        if entity_id != identity[0]:
            raise SessionUserEntityError
        self.info["checked_user"] = checked

    def get(self, model, primary_key, **kwargs) -> Mapped["Base"]:
        """
        Overrides sqlalchemy the get method to use select thereby ensuring global filters
        are applied.

        Args:
            model (`DeclarativeBase`): The model class.
            primary_key (`int`): The primary key of the instance being fetched.

        Returns:
            The model instance if found, else None.

        """
        return self.scalar(
            select(model).where(model.id == primary_key).execution_options(**kwargs)
        )

    def flush(self, objects=None) -> None:
        """Flushes the session, then posts the exchange differences of the Assignments saved.

        An Assignment is validated while the session flushes, and posting its exchange
        difference takes flushes of its own, which SQLAlchemy does not allow inside a
        flush. So validation queues the Assignment, and its difference is posted here once
        the flush that saved it is over, in the same database transaction. A failure
        leaves both for the caller to roll back. Posting flushes again; Assignments saved
        by those flushes are posted by the same loop.

        Args:
            objects: Passed on to the sqlalchemy flush.
        """
        super().flush(objects)
        if self.info.get("posting_exchange_differences"):
            return
        self.info["posting_exchange_differences"] = True
        try:
            while self.info.get(PENDING_EXCHANGE_DIFFERENCES):
                pending = self.info.pop(PENDING_EXCHANGE_DIFFERENCES)
                for assignment in pending:
                    # Skip an Assignment queued by a flush that then failed.
                    if inspect(assignment).persistent:
                        assignment.post_exchange_difference(self)
        finally:
            self.info["posting_exchange_differences"] = False

    def delete(self, instance) -> bool:
        """Overrides the sqlalchemy delete method to enable model recycling.

        This method flushes but does not commit; the caller owns the
        transaction and must commit when its unit of work is complete.

        Args:
            instance (`DeclarativeBase`): The model instance.

        Returns:
            True if successful, else False.

        Raises:
            SessionEntityError: If the instance being deleted is the session Entity.
        """

        check_write_isolation(self, instance, entity_itself=True, require_bound=True)
        if isinstance(instance, Assignment):
            instance.validate_delete(self)
            return self.erase(instance)

        if hasattr(instance, "validate_delete"):
            instance.validate_delete(self)

        if isinstance(instance, Entity) and instance.id == self.entity.id:
            raise SessionEntityError
        instance.deleted_at = instance.updated_at = datetime.now(timezone.utc)

        # Appended through the relationship, so instance.history is current for a
        # restore in the same transaction (it is no longer expired by a commit).
        # The id is set too: adding the record to the session can autoflush it before the
        # relationship would.
        instance.history.append(
            Recycled(
                recycled_id=instance.id,
                recycled_by_id=self.user_id,
                entity_id=(
                    instance.id
                    if isinstance(instance, Entity)
                    else instance.entity_id
                ),
            )
        )
        self.flush()
        return True

    def restore(self, instance) -> bool:
        """Restore a deleted/recycled model instance.

        This method flushes but does not commit; the caller owns the
        transaction and must commit when its unit of work is complete.

        Args:
            instance (`DeclarativeBase`): The model instance.

        Returns:
            True if successful, else False.

        Raises:
            Whatever restoring the instance would, if it cannot be restored.

        """

        check_write_isolation(self, instance, entity_itself=True, require_bound=True)
        if instance.destroyed_at is not None:
            return False  # destroyed models cannot be restored
        if hasattr(instance, "validate_restore"):
            instance.validate_restore(self)

        recycled = instance.history[-1]
        instance.deleted_at = None
        instance.updated_at = recycled.restored_at = datetime.now(timezone.utc)
        recycled.restored_by_id = self.user_id
        self.flush()
        return True

    def destroy(self, instance) -> bool:
        """Mark a model instance as destroyed, i.e. permanently delete.

        This method flushes but does not commit; the caller owns the
        transaction and must commit when its unit of work is complete.

        Args:
            instance (`DeclarativeBase`): The model instance.

        Returns:
            True.

        Raises:
            Whatever deleting the instance would, if it cannot be deleted.

        """

        check_write_isolation(self, instance, entity_itself=True, require_bound=True)
        if hasattr(instance, "validate_delete"):
            instance.validate_delete(self)
        instance.destroyed_at = instance.updated_at = datetime.now(timezone.utc)
        if self.user_id is not None:
            # Kept with the deletion it follows, or on a row of its own when the record
            # was not deleted first. Without a User nothing is added, as before.
            history = instance.history
            if not history or history[-1].restored_at is not None:
                history.append(
                    Recycled(
                        recycled_id=instance.id,
                        entity_id=(
                            instance.id
                            if isinstance(instance, Entity)
                            else instance.entity_id
                        ),
                    )
                )
            history[-1].destroyed_by_id = self.user_id
        self.flush()
        return True

    def erase(self, instance) -> bool:
        """Completely remove an instance from the database.

        Erasing a Ledger re-links the chain: every later Ledger of
        the same Entity is rehashed against its new predecessor, in
        id order, so the chain stays verifiable. Erasing the chain
        head leaves the next Ledger as the new head with no
        predecessor. Erasing the last Ledger of an Entity has no
        successors, so nothing is rehashed. Refusing the erase while
        successors exist was considered and not chosen; the re-link
        keeps the chain verifiable instead. The Ledger path flushes
        but does not commit; the caller owns the transaction and
        must commit.

        Args:
            instance (`DeclarativeBase`): The model instance.

        Raises:
            WeakHashingAlgorithmError: If a Ledger with successors is erased while the
                configured algorithm is a weak one, before anything is changed.
            ValueError: If a Ledger with successors is erased while the hashes are keyed
                with a blank or the demonstration salt, before anything is changed.

        Returns:
            True.

        """
        check_write_isolation(self, instance, entity_itself=True, require_bound=True)
        if isinstance(instance, Ledger):
            connection = self.connection()
            new_predecessor_id = instance.previous_hash_id
            successors = (
                self.scalars(
                    select(Ledger)
                    .where(Ledger.entity_id == instance.entity_id)
                    .where(Ledger.id > instance.id)
                    .order_by(Ledger.id)
                    .execution_options(ignore_isolation=True, include_deleted=True)
                ).all()
            )
            if successors:
                # The successors are re-hashed below: refuse settings they can't be
                # re-hashed with before anything is changed, not after the delete.
                check_writable_hashing()
            # Point every Ledger linked to this one at its
            # predecessor before deleting, so the foreign key stays
            # valid. That is normally only the immediate successor,
            # but a link written by hand or by an older version may
            # come from any row.
            connection.execute(
                update(Ledger)
                .where(Ledger.previous_hash_id == instance.id)
                .values(previous_hash_id=new_predecessor_id)
            )
            super().delete(instance)
            self.flush()
            # Rehash every successor in id order against its new
            # predecessor (each one's hash takes its predecessor's
            # hash as input, so the whole tail changes). When there
            # are no successors there is nothing to rehash.
            if successors:
                Ledger.rehash_from(connection, instance.entity_id, successors[0].id)
            # The tail was rewritten through Core: expire what the
            # session holds, so a check before the commit reads the
            # new hashes and links rather than the old ones.
            for ledger in self.identity_map.values():
                if isinstance(ledger, Ledger) and ledger is not instance:
                    self.expire(ledger, ["hash", "previous_hash_id"])
            return True
        super().delete(instance)
        return True
