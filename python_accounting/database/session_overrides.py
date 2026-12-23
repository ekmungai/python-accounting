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
from python_accounting.models.assignment import PENDING_EXCHANGE_DIFFERENCES
from python_accounting.exceptions import SessionEntityError, UnsavedUserError


class SessionOverridesMixin:
    """
    Session overrides class.
    """

    user: User | None = None
    """
    (`User`, optional): The User the session acts for. Set it to have the Transactions that
    are recorded and posted, the records deleted and the Reporting Periods whose status
    changes carry the User's id.
    """

    @property
    def user_id(self) -> int | None:
        """
        The id of the User the session acts for, None if it has none.

        Raises:
            UnsavedUserError: If the User is not saved yet.
        """
        if self.user is None:
            return None
        if self.user.id is None:
            raise UnsavedUserError
        return self.user.id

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
                entity_id=self.entity.id,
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

        """

        if instance.destroyed_at is not None:
            return False  # destroyed models cannot be restored

        recycled = instance.history[-1]
        instance.deleted_at = None
        instance.updated_at = recycled.restored_at = datetime.now(timezone.utc)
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

        if hasattr(instance, "validate_delete"):
            instance.validate_delete(self)
        instance.destroyed_at = instance.updated_at = datetime.now(timezone.utc)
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

        Returns:
            True.

        """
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
