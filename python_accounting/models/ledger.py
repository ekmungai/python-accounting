# models/ledger.py
# Copyright (C) 2024 - 2028 the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents an entry in the Ledger.

"""
import hashlib
from datetime import datetime
from copy import deepcopy
from decimal import Decimal
from enum import StrEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import String, ForeignKey, Enum, Index, select, update
from python_accounting.mixins import IsolatingMixin
from python_accounting.config import config
from python_accounting.models.base import amount_type
from python_accounting.models import Recyclable, Balance, Transaction


#: Hash algorithms accepted for Ledger hashes. Anything else, including
#: md5 and sha1, is refused at the point the algorithm is read.
SUPPORTED_HASH_ALGORITHMS = frozenset(
    {"sha256", "sha384", "sha512", "sha3_256", "sha3_512"}
)
"""(frozenset): The hashing algorithms accepted for Ledger hashes."""

#: Sentinel for "no predecessor passed to get_hash": None is a real
#: answer (the chain head has no predecessor), so the lookup must be
#: told apart from a passed None.
_UNSET = object()


def _hashing_algorithm() -> str:
    """The configured hashing algorithm, refused unless allowlisted."""
    algorithm = config.hashing["algorithm"]
    if algorithm not in SUPPORTED_HASH_ALGORITHMS:
        raise ValueError(
            f"Unsupported hashing algorithm {algorithm!r}; "
            f"allowed algorithms are {sorted(SUPPORTED_HASH_ALGORITHMS)}."
        )
    return algorithm


def _hash_input_values(source, predecessor_hash) -> list:
    """The ordered hash-input values for a Ledger-like source.

    `source` may be a Ledger instance or a Core row: both expose the
    same field names. The transaction date is truncated to seconds
    and the amount is rounded to 4 places, exactly as the entity
    chain in #45 hashes them: the input is unchanged from #45, so
    every stored hash keeps verifying. This one list is the hash
    input for `get_hash` and for the tail rehash, so the two can never
    drift apart.
    """
    return [
        source.transaction_date.replace(microsecond=0),
        source.entry_type,
        round(Decimal(source.amount), 4).normalize(),
        predecessor_hash,
        source.entity_id,
        source.transaction_id,
        source.currency_id,
        source.post_account_id,
        source.folio_account_id,
        source.line_item_id,
        source.tax_id,
    ]


def _digest_hash(algorithm, values) -> str:
    """The hex digest of the comma-joined hash-input values."""
    return getattr(hashlib, algorithm)(
        ",".join(map(str, values)).encode()
    ).hexdigest()


class Ledger(  # pylint: disable=too-many-instance-attributes
    IsolatingMixin, Recyclable
):
    """Represents an entry in the Ledger. (Should never have to be invoked directly)."""

    __mapper_args__ = {"polymorphic_identity": "Ledger"}
    __table_args__ = (
        # The entity hash chain looks up the previous Ledger record of an Entity on every insert
        # and verification: WHERE entity_id = ? AND id < ? ORDER BY id DESC LIMIT 1.
        Index("ix_ledger_entity_id_id", "entity_id", "id"),
    )

    id: Mapped[int] = mapped_column(ForeignKey("recyclable.id"), primary_key=True)
    """(int): The primary key of the ledger database record."""
    transaction_date: Mapped[datetime] = mapped_column()
    """(datetime): The date of the Transaction associated with the Ledger."""
    entry_type: Mapped[StrEnum] = mapped_column(Enum(Balance.BalanceType))
    """(BalanceType): The side of the double entry to which the Ledger is posted."""
    amount: Mapped[Decimal] = mapped_column(amount_type())
    """(Decimal): The amount posted to the Ledger by the entry."""
    hash: Mapped[str] = mapped_column(String(500), nullable=True)
    """(str): The encoded contents of the Ledger entry.

    Deliberately nullable: the hash is set in the same flush and
    transaction that creates the row (AccountingSession after_flush),
    so no other transaction ever sees a NULL hash, and the
    verification walk flags any Ledger with a NULL hash as a failure.
    """
    previous_hash_id: Mapped[int] = mapped_column(
        ForeignKey("ledger.id"), nullable=True
    )
    """(`int`, optional): The id of the previous Ledger in this Entity's
    hash chain; None for the first Ledger of an Entity. The verification
    walk follows this link instead of re-deriving it."""
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("transaction.id", ondelete="RESTRICT")
    )
    """(int): The id of the Transaction associated with the Ledger."""
    currency_id: Mapped[int] = mapped_column(
        ForeignKey("currency.id", ondelete="RESTRICT")
    )
    """(int): The id of the Currency associated with the Ledger."""
    post_account_id: Mapped[int] = mapped_column(
        ForeignKey("account.id", ondelete="RESTRICT")
    )
    """(int): The id of the Account to which the Ledger is posted."""
    folio_account_id: Mapped[int] = mapped_column(
        ForeignKey("account.id", ondelete="RESTRICT")
    )
    """(int): The id of the Account to which the opposite side of Ledger is posted."""
    line_item_id: Mapped[int] = mapped_column(
        ForeignKey("line_item.id", ondelete="RESTRICT"), nullable=True
    )
    """(`int`, optional): The id of the Line Item associated with the Ledger."""
    tax_id: Mapped[int] = mapped_column(
        ForeignKey("tax.id", ondelete="RESTRICT"), nullable=True
    )
    """(`int`, optional): The id of the Tax associated with the Ledger."""

    # relationships
    transaction: Mapped["Transaction"] = relationship(foreign_keys=[transaction_id])
    """(Transaction): The Transaction associated with the Ledger."""
    currency: Mapped["Currency"] = relationship(foreign_keys=[currency_id])
    """(Currency): The Currency associated with the Ledger."""
    post_account: Mapped["Account"] = relationship(foreign_keys=[post_account_id])
    """(Account): The main Account associated with the Ledger."""
    folio_account: Mapped["Account"] = relationship(foreign_keys=[folio_account_id])
    """(Account): The oppeite double entry Account associated with the Ledger."""
    line_item: Mapped["LineItem"] = relationship(foreign_keys=[line_item_id])
    """(LineItem): The LineItem associated with the Ledger."""

    def __repr__(self) -> str:
        return f"""Post {self.post_account.name},
         Folio {self.folio_account.name}
         <{self.entry_type}> :
         {self.amount}"""

    @staticmethod
    def _allocate_amount(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        session, post, amount, posts, folios, transaction, entry_type
    ) -> None:
        if amount == 0:
            posts.pop(0)
            return Ledger._make_compound_ledgers(
                session, posts, folios, transaction, entry_type
            )
        folio, folio_amount = folios[0]
        ledger = Ledger(
            transaction_id=transaction.id,
            currency_id=transaction.currency_id,
            transaction_date=transaction.transaction_date,
            entity_id=transaction.entity_id,
            entry_type=entry_type,
            post_account_id=post,
            folio_account_id=folio,
        )

        if folio_amount > amount:
            ledger.amount = amount
            folios[0][1] -= amount
            amount = 0
        else:
            ledger.amount = folio_amount
            amount -= folio_amount
            folios.pop(0)

        session.add(ledger)

        return Ledger._allocate_amount(
            session, post, amount, posts, folios, transaction, entry_type
        )

    @staticmethod
    def _make_compound_ledgers(
        session,
        posts: list,
        folios: list,
        transaction: Transaction,
        entry_type: Balance.BalanceType,
    ) -> None:
        if posts == []:
            return None
        post, post_amount = posts[0]
        return Ledger._allocate_amount(
            session, post, post_amount, posts, folios, transaction, entry_type
        )

    @staticmethod
    def _post_compound(session, transaction: Transaction) -> None:
        # Debit amounts ledgers
        debit_ledgers, credit_ledgers = transaction.get_compound_entries()
        Ledger._make_compound_ledgers(
            session,
            debit_ledgers,
            credit_ledgers,
            transaction,
            Balance.BalanceType.DEBIT,
        )

        # Credit amounts ledgers
        debit_ledgers, credit_ledgers = transaction.get_compound_entries()
        Ledger._make_compound_ledgers(
            session,
            credit_ledgers,
            debit_ledgers,
            transaction,
            Balance.BalanceType.CREDIT,
        )

    @staticmethod
    def _transaction_ledgers(transaction: Transaction) -> tuple:
        post, folio = Ledger(), Ledger()
        post.entity_id = folio.entity_id = transaction.entity_id
        post.entry_type, folio.entry_type = (
            (
                Balance.BalanceType.CREDIT,
                Balance.BalanceType.DEBIT,
            )
            if transaction.credited
            else (
                Balance.BalanceType.DEBIT,
                Balance.BalanceType.CREDIT,
            )
        )
        return post, folio

    @staticmethod
    def _post_simple(session, transaction: Transaction) -> None:
        for line_item in transaction.line_items:
            amount = line_item.amount * line_item.quantity
            post, folio = Ledger._transaction_ledgers(transaction)
            post.transaction_id = folio.transaction_id = transaction.id
            post.currency_id = folio.currency_id = transaction.currency_id
            post.transaction_date = folio.transaction_date = (
                transaction.transaction_date
            )
            post.line_item_id = folio.line_item_id = line_item.id

            if line_item.tax_id:
                tax_post, tax_folio = deepcopy(post), deepcopy(folio)
                tax_post.amount = tax_folio.amount = (
                    amount - (amount / (1 + line_item.tax.rate / Decimal("100")))
                    if line_item.tax_inclusive
                    else amount * line_item.tax.rate / 100
                )
                tax_post.post_account_id = tax_folio.folio_account_id = (
                    line_item.account_id
                    if line_item.tax_inclusive
                    else transaction.account_id
                )
                tax_post.folio_account_id = tax_folio.post_account_id = (
                    line_item.tax.account_id
                )

                session.add(tax_post)
                session.flush()

                session.add(tax_folio)
                session.flush()

            post.tax_id = folio.tax_id = line_item.tax_id
            post.amount = folio.amount = amount

            post.post_account_id = folio.folio_account_id = transaction.account_id
            post.folio_account_id = folio.post_account_id = line_item.account_id

            session.add(post)
            session.flush()

            session.add(folio)
            session.flush()

    @staticmethod
    def post(session, transaction: Transaction) -> None:
        """
        Posts the Transaction to the ledger.

        This method flushes but does not commit; the caller owns the
        transaction and must commit when its unit of work is complete.
        That way a posting that fails part-way leaves nothing
        committed, and posting never commits unrelated pending work.

        Args:
            session (Session): The accounting session to which the Account belongs.
            transaction (Transaction): The Transaction to be posted.
        """
        if transaction.compound:
            Ledger._post_compound(session, transaction)
        else:
            Ledger._post_simple(session, transaction)
        session.flush()

    def get_predecessor(self, connection, locking=False):
        """The previous Ledger in this Entity's hash chain.

        The predecessor is the latest Ledger for the same Entity with a
        smaller id, not the row at ``id - 1``: Ledger ids share the
        recyclable id space with every other model, so ``id - 1`` is
        very often a non-Ledger row or a gap. Only the predecessor's
        id and hash are read: a Core connection returns raw columns
        for an ORM select, so the entity itself is not loaded here.

        Args:
            connection (Connection): The database connection to read
                the predecessor from.
            locking (bool): Whether to use a locking read, which sees
                the latest committed predecessor whatever the
                transaction's snapshot. Defaults to False.

        Returns:
            Row | None: The predecessor's id and hash (``row.id``,
                ``row.hash``), or None for the first Ledger of an
                Entity.
        """
        query = (
            select(Ledger.id, Ledger.hash)
            .where(Ledger.entity_id == self.entity_id)
            .where(Ledger.id < self.id)
            .order_by(Ledger.id.desc())
            .limit(1)
        )
        if locking:
            # A locking read sees the latest committed predecessor
            # whatever the transaction's snapshot (#56). Used when
            # the hash is stored, not when it is verified.
            query = query.with_for_update(read=True)
        return connection.execute(query).first()

    def get_hash(self, connection, previous=_UNSET, locking=False, chain=None) -> str:
        """Calculate the hash of the Ledger.

        The hash input is the one the entity chain in #45 introduced
        and is unchanged here: the transaction date truncated to
        seconds, the entry type, the amount rounded to 4 places, the
        predecessor's hash (or the configured salt for the first
        Ledger of an Entity), and the entity, transaction, currency,
        post, folio, line item, and tax ids. Existing rows keep
        verifying with no migration and no rehash.

        Args:
            connection (Connection): The database connection of the accounting session
            to which the Ledger belongs.
            previous (Row | None): The predecessor row, already looked up
                by the caller (``row.id``, ``row.hash``). When omitted
                it is looked up here. Only used when the chain is
                ``entity``: in ``legacy`` mode the row at ``id - 1``
                is always used, as before.
            locking (bool): Whether to read the previous Ledger record
                with a locking read when it is looked up here, which
                sees the latest committed record whatever the
                transaction's snapshot. Used when the hash is stored,
                not when it is verified. Defaults to False.
            chain (str): The hash chain to hash under, 'legacy' or
                'entity'. Defaults to the configured one.

        Returns:
            str: The hex digest of the Ledger's contents.

        Raises:
            ValueError: If the configured hashing algorithm is not in
                SUPPORTED_HASH_ALGORITHMS.
        """
        algorithm = _hashing_algorithm()

        if (chain or config.hashing.get("chain", "legacy")) == "entity":
            if previous is _UNSET:
                previous = self.get_predecessor(connection, locking=locking)
            predecessor_hash = previous.hash if previous else config.hashing["salt"]
        else:
            last = connection.execute(
                select(Ledger).where(Ledger.id == self.id - 1)
            ).fetchone()
            predecessor_hash = last.hash if last else config.hashing["salt"]

        return _digest_hash(
            algorithm, _hash_input_values(self, predecessor_hash)
        )

    @staticmethod
    def rehash_from(connection, entity_id, start_id) -> None:
        """Recompute the hash of a chain tail, in id order.

        Every Ledger of the Entity with id >= ``start_id`` is
        rehashed, together with its ``previous_hash_id``, using Core
        reads and writes on the given connection. Only the hash and
        the predecessor link are written: a rehash never touches
        ``updated_at``, so erasing a Ledger does not mark its
        successors as modified.

        This exists only for the erase path in
        ``SessionOverridesMixin.erase``: erasing a Ledger re-links
        its successors against the new predecessor, and each
        successor's hash takes its predecessor's hash as input, so
        the tail must be rehashed for the chain to stay verifiable.
        It is never run for an ordinary edit: a posted Ledger keeps
        its hash, and an edit through the library fails verification
        instead of being re-signed. In ``legacy`` mode each tail
        row is rehashed against the row at ``id - 1``, as that
        mode's hashes are computed; in ``entity`` mode the tail is
        rehashed against the new predecessor chain.

        Args:
            connection (Connection): The database connection of the
                accounting session.
            entity_id (int): The Entity whose chain is rehashed.
            start_id (int): The id of the first Ledger to rehash.
        """
        algorithm = _hashing_algorithm()
        entity_chain = config.hashing.get("chain", "legacy") == "entity"
        predecessor = connection.execute(
            select(Ledger.id, Ledger.hash)
            .where(Ledger.entity_id == entity_id)
            .where(Ledger.id < start_id)
            .order_by(Ledger.id.desc())
            .limit(1)
        ).first()
        predecessor_id = predecessor.id if predecessor else None
        predecessor_hash = (
            predecessor.hash if predecessor else config.hashing["salt"]
        )
        tail = connection.execute(
            select(
                Ledger.id,
                Ledger.transaction_date,
                Ledger.entry_type,
                Ledger.amount,
                Ledger.entity_id,
                Ledger.transaction_id,
                Ledger.currency_id,
                Ledger.post_account_id,
                Ledger.folio_account_id,
                Ledger.line_item_id,
                Ledger.tax_id,
            )
            .where(Ledger.entity_id == entity_id)
            .where(Ledger.id >= start_id)
            .order_by(Ledger.id)
        ).all()
        for row in tail:
            if not entity_chain:
                last = connection.execute(
                    select(Ledger.hash).where(Ledger.id == row.id - 1)
                ).fetchone()
                predecessor_hash = last.hash if last else config.hashing["salt"]
            new_hash = _digest_hash(
                algorithm, _hash_input_values(row, predecessor_hash)
            )
            connection.execute(
                update(Ledger)
                .where(Ledger.id == row.id)
                .values(hash=new_hash, previous_hash_id=predecessor_id)
            )
            predecessor_id = row.id
            predecessor_hash = new_hash
