# models/ledger.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents an entry in the Ledger.

"""
import hashlib
import hmac
from datetime import datetime
from copy import deepcopy
from decimal import Decimal
from enum import StrEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import String, ForeignKey, Enum, Index, select, update, func
from python_accounting.mixins import IsolatingMixin
from python_accounting.config import config, check_keyed, check_strong_algorithm
from python_accounting.models.base import amount_type, rate_type, RATE_SCALE
from python_accounting.models import Recyclable, Balance, Transaction
from python_accounting.exceptions import PostedTransactionError


#: Sentinel for "no predecessor passed to get_hash": None is a real
#: answer (the chain head has no predecessor), so the lookup must be
#: told apart from a passed None.
_UNSET = object()


def _hash_input_values(source, predecessor_hash) -> list:
    """The ordered hash-input values for a Ledger-like source.

    `source` may be a Ledger instance or a Core row: both expose the
    same field names. The transaction date is truncated to seconds
    and the amount is rounded to 4 places, exactly as the entity
    chain in #45 hashes them. This one list is the hash input for
    `get_hash` and for the tail rehash, so the two can never drift
    apart.

    The rate and the amount in the reporting currency are appended
    when the row was converted, that is unless the rate is 1 and the
    local amount equals the amount. A row in the reporting currency
    therefore hashes exactly as before #66, so every stored hash keeps
    verifying with no rehash, while a converted row commits to its
    rate and local amount. Changing either on a converted row, or
    making a converted row look unconverted, changes the number of
    values hashed and so the hash.
    """
    values = [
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
    rate = Decimal(1) if source.rate is None else Decimal(source.rate)
    amount = round(Decimal(source.amount), 4)
    local_amount = (
        amount if source.local_amount is None else round(Decimal(source.local_amount), 4)
    )
    if rate != 1 or local_amount != amount:
        values += [
            round(rate, RATE_SCALE).normalize(),
            local_amount.normalize(),
        ]
    return values


def hashing_settings(hashing=None, chain=None) -> dict:
    """The hashing settings to hash under: the configured ones, with any given replacing them.

    Args:
        hashing (dict): Any of 'salt', 'algorithm', 'chain' and 'keyed', in place of the
            configured ones. Defaults to None, for the configured settings.
        chain (str): The chain, in place of the configured one or that in `hashing`.

    Returns:
        dict: The salt, algorithm, chain and whether the hashes are keyed.
    """
    settings = {"chain": "legacy", "keyed": False, **config.hashing, **(hashing or {})}
    if chain is not None:
        settings["chain"] = chain
    return settings


def check_writable_hashing() -> None:
    """
    Refuses configured hashing settings that new Ledger hashes may not be written with.

    Called before anything is written by every path that writes Ledger hashes: posting,
    erasing a Ledger with successors, and `rehash_from` (#70, #82).

    Raises:
        WeakHashingAlgorithmError: If the algorithm is not one of `STRONG_ALGORITHMS`.
        ValueError: If the hashes are keyed with a salt that protects nothing, such as a
            blank one or the demonstration one.
    """
    settings = hashing_settings()
    check_strong_algorithm(settings["algorithm"])
    check_keyed(settings["keyed"], settings["salt"])


def _digest_hash(settings, values) -> str:
    """The hex digest of the comma-joined hash-input values.

    Keyed (#82), it is an HMAC with the salt as its key, so no hash can be
    recomputed without the salt, not only an Entity's first.
    """
    message = ",".join(map(str, values)).encode()
    if settings.get("keyed"):
        return hmac.new(
            settings["salt"].encode(), message, settings["algorithm"]
        ).hexdigest()
    return getattr(hashlib, settings["algorithm"])(message).hexdigest()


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
    """(Decimal): The amount posted to the Ledger by the entry, in the Ledger's Currency."""
    rate: Mapped[Decimal] = mapped_column(rate_type(), default=1, server_default="1")
    """(Decimal): The exchange rate of the Transaction when it was posted: reporting
    Currency units per one unit of the Ledger's Currency."""
    local_amount: Mapped[Decimal] = mapped_column(
        amount_type(),
        default=lambda context: context.get_current_parameters()["amount"],
    )
    """(Decimal): The amount in the Entity's reporting Currency: the amount times the rate,
    rounded to 4 places. Reports add these. Defaults to the amount, as the rate defaults
    to 1."""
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
    def amount_sum(local: bool = False):
        """
        The sum of Ledger amounts, as a query column labelled amount.

        Args:
            local (bool): Whether to add the amounts in the Entity's reporting Currency
                instead of the amounts in each Ledger's Currency. Defaults to False.

        Returns:
            Label: The sum column.
        """
        return func.sum(  # pylint: disable=not-callable
            Ledger.local_amount if local else Ledger.amount
        ).label("amount")

    @staticmethod
    def _set_amount(ledger, amount, transaction: Transaction, local=None) -> None:
        """Set the amount of a Ledger, and its rate and amount in the reporting Currency.

        Both sides of a double entry get the same amount, so they get the same local
        amount and the entry balances in the reporting Currency too. `local`, from
        `_local_amounts`, is the local amount when it is shared out rather than rounded.
        """
        from python_accounting.utils.rounding import (  # pylint: disable=import-outside-toplevel
            money_quantize,
        )

        rate = Decimal(1 if transaction.exchange_rate is None else transaction.exchange_rate)
        ledger.amount = amount
        ledger.rate = rate
        reporting = transaction.entity.currency
        ledger.local_amount = (
            local
            if local is not None
            else money_quantize(
                Decimal(amount) * rate, reporting.decimal_places if reporting else None
            )
        )

    @staticmethod
    def _local_amounts(transaction: Transaction, entries: list) -> list:
        """The local amounts of a Transaction's double entries, where they are shared out.

        With the reporting Currency's decimal places set, rounding each entry on its own
        could leave the main Account at more or less than the Transaction's amount
        converted once, and a document settled in full at the same rate would leave a
        local balance. The converted amount is rounded once and shared over the entries
        on the main Account by largest remainder, as tax is. The other entries, and every
        entry while no places are set, are None: each is rounded on its own.

        Args:
            transaction (Transaction): The Transaction being posted.
            entries (list): (amount, on the main Account) for each double entry.

        Returns:
            list: The local amount of each entry, or None.
        """
        from python_accounting.utils.rounding import (  # pylint: disable=import-outside-toplevel
            allocate_largest_remainder,
            money_quantize,
        )

        reporting = transaction.entity.currency
        places = reporting.decimal_places if reporting else None
        shared = [None] * len(entries)
        main = [i for i, (_, on_main) in enumerate(entries) if on_main]
        if places is None or not main:
            return shared
        rate = Decimal(1 if transaction.exchange_rate is None else transaction.exchange_rate)
        raw = [Decimal(entries[i][0]) * rate for i in main]
        total = money_quantize(sum(raw, Decimal(0)), places)
        for i, local in zip(main, allocate_largest_remainder(total, raw, places=places)):
            shared[i] = local
        return shared

    @staticmethod
    def _compound_parts(debit_amounts: list, credit_amounts: list) -> list:
        """Each debit amount matched against the credit amounts in turn.

        Returns:
            list: (debited Account id, credited Account id, amount), one per part. A
            loop, so the number of Line Items is not bound by Python's recursion limit.
        """
        credit_amounts = [[account, amount] for account, amount in credit_amounts]
        parts = []
        for debit, amount in debit_amounts:
            while amount != 0:
                credit, credit_amount = credit_amounts[0]
                part = min(amount, credit_amount)
                if part:
                    parts.append((debit, credit, part))
                amount -= part
                if part == credit_amount:
                    credit_amounts.pop(0)
                else:
                    credit_amounts[0][1] -= part
        return parts

    @staticmethod
    def _post_compound(session, transaction: Transaction) -> None:
        debit_amounts, credit_amounts = transaction.get_compound_entries()
        parts = Ledger._compound_parts(debit_amounts, credit_amounts)
        main = transaction.account_id
        locals_ = Ledger._local_amounts(
            transaction,
            [(amount, main in (debit, credit)) for debit, credit, amount in parts],
        )
        # The debit Ledgers, then the credit Ledgers, each part with the same amounts
        for entry_type in (Balance.BalanceType.DEBIT, Balance.BalanceType.CREDIT):
            for (debit, credit, amount), local in zip(parts, locals_):
                ledger = Ledger(
                    transaction_id=transaction.id,
                    currency_id=transaction.currency_id,
                    transaction_date=transaction.transaction_date,
                    entity_id=transaction.entity_id,
                    entry_type=entry_type,
                    post_account_id=(
                        debit if entry_type == Balance.BalanceType.DEBIT else credit
                    ),
                    folio_account_id=(
                        credit if entry_type == Balance.BalanceType.DEBIT else debit
                    ),
                )
                Ledger._set_amount(ledger, amount, transaction, local)
                session.add(ledger)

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
        # pylint: disable-next=protected-access
        (_, tax_amounts), lines = transaction._line_tax_amounts()
        tax_by_line = {
            id(line_item): amount for line_item, amount in zip(lines, tax_amounts)
        }
        # The double entries in the order they are posted: each line's tax, if any,
        # then the line. Inclusive tax moves between the line's Account and the Tax's.
        entries = []
        for line_item in lines:
            if line_item.tax_id and line_item.tax.rate != 0:
                entries.append((tax_by_line[id(line_item)], not line_item.tax_inclusive))
            entries.append((transaction.line_amount(line_item), True))
        locals_ = iter(Ledger._local_amounts(transaction, entries))
        for line_item in lines:
            amount = transaction.line_amount(line_item)
            post, folio = Ledger._transaction_ledgers(transaction)
            post.transaction_id = folio.transaction_id = transaction.id
            post.currency_id = folio.currency_id = transaction.currency_id
            post.transaction_date = folio.transaction_date = (
                transaction.transaction_date
            )
            post.line_item_id = folio.line_item_id = line_item.id

            # A zero rated Tax has no Account and nothing to post. The Ledgers below
            # still carry its id.
            if line_item.tax_id and line_item.tax.rate != 0:
                tax_post, tax_folio = deepcopy(post), deepcopy(folio)
                # The same quantized per-line tax the Transaction.tax summary
                # reports, so the summary and the stored ledgers agree.
                tax_local = next(locals_)
                Ledger._set_amount(
                    tax_post, tax_by_line[id(line_item)], transaction, tax_local
                )
                Ledger._set_amount(
                    tax_folio, tax_by_line[id(line_item)], transaction, tax_local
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
            local = next(locals_)
            Ledger._set_amount(post, amount, transaction, local)
            Ledger._set_amount(folio, amount, transaction, local)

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
        # The Ledgers are added by id, so the Transaction's own list may have been loaded
        # empty before this. A commit would expire it, but not every session expires on
        # commit (get_async_session), and is_posted has to be right before the commit too.
        session.expire(transaction, ["ledgers"])

    @staticmethod
    def post_reversal(session, transaction: Transaction, reversal: Transaction) -> None:
        """
        Posts the opposite of each of a Transaction's Ledgers. Flushes but does not commit.

        Args:
            session (Session): The accounting session to which the Transaction belongs.
            transaction (Transaction): The posted Transaction being reversed.
            reversal (Transaction): The Journal Entry reversing it.
        """
        sides = Balance.BalanceType
        for ledger in sorted(transaction.ledgers, key=lambda row: row.id):
            session.add(
                Ledger(
                    transaction_id=reversal.id,
                    transaction_date=reversal.transaction_date,
                    entity_id=ledger.entity_id,
                    entry_type=(
                        sides.CREDIT
                        if ledger.entry_type == sides.DEBIT
                        else sides.DEBIT
                    ),
                    post_account_id=ledger.post_account_id,
                    folio_account_id=ledger.folio_account_id,
                    currency_id=ledger.currency_id,
                    tax_id=ledger.tax_id,
                    amount=ledger.amount,
                    rate=ledger.rate,
                    local_amount=ledger.local_amount,
                )
            )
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

    def get_hash(
        self, connection, locking=False, chain=None, *, previous=_UNSET, hashing=None
    ) -> str:
        """Calculate the hash of the Ledger.

        The hash input is the one the entity chain in #45 introduced,
        extended for #66: the transaction date truncated to
        seconds, the entry type, the amount rounded to 4 places, the
        predecessor's hash (or the configured salt for the first
        Ledger of an Entity), and the entity, transaction, currency,
        post, folio, line item, and tax ids, then, for a row
        converted from a foreign Currency, its rate and local amount
        (see `_hash_input_values`). Existing rows keep verifying with
        no migration and no rehash. With `keyed` set, the digest is
        an HMAC keyed with the salt (#82).

        Args:
            connection (Connection): The database connection of the accounting session
            to which the Ledger belongs.
            locking (bool): Whether to read the previous Ledger record
                with a locking read when it is looked up here, which
                sees the latest committed record whatever the
                transaction's snapshot. Used when the hash is stored,
                not when it is verified. Defaults to False.
            chain (str): The hash chain to hash under, 'legacy' or
                'entity'. Defaults to the configured one.
            previous (Row | None): Keyword only. The predecessor row,
                already looked up by the caller (``row.id``,
                ``row.hash``). When omitted it is looked up here. Only
                used when the chain is ``entity``: in ``legacy`` mode
                the row at ``id - 1`` is always used, as before.
            hashing (dict): Keyword only. Any of 'salt', 'algorithm',
                'chain' and 'keyed' to hash under in place of the configured ones,
                as `rehash_ledgers` does. `chain` takes precedence.

        Returns:
            str: The hex digest of the Ledger's contents.
        """
        settings = hashing_settings(hashing, chain)

        if settings["chain"] == "entity":
            if previous is _UNSET:
                previous = self.get_predecessor(connection, locking=locking)
            predecessor_hash = previous.hash if previous else settings["salt"]
        else:
            last = connection.execute(
                select(Ledger).where(Ledger.id == self.id - 1)
            ).fetchone()
            predecessor_hash = last.hash if last else settings["salt"]

        return _digest_hash(settings, _hash_input_values(self, predecessor_hash))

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

        Raises:
            WeakHashingAlgorithmError: If the configured algorithm is not
                one new hashes may be written with, before anything is
                written.
            ValueError: If the hashes are keyed with a salt that protects
                nothing, such as the demonstration one (#82), before
                anything is written.
        """
        check_writable_hashing()
        settings = hashing_settings()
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
            predecessor.hash if predecessor else settings["salt"]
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
                Ledger.rate,
                Ledger.local_amount,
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
                predecessor_hash = last.hash if last else settings["salt"]
            new_hash = _digest_hash(settings, _hash_input_values(row, predecessor_hash))
            connection.execute(
                update(Ledger)
                .where(Ledger.id == row.id)
                .values(hash=new_hash, previous_hash_id=predecessor_id)
            )
            predecessor_id = row.id
            predecessor_hash = new_hash

    def validate_delete(self, _) -> None:
        """
        Refuses deleting the Ledger: the other side of its double entry would be left
        on its own, so the books would no longer balance.

        Args:
            session (Session): The accounting session to which the Ledger belongs.

        Raises:
            PostedTransactionError: Always.

        Returns:
            None
        """
        raise PostedTransactionError(
            "A Ledger of a Posted Transaction cannot be deleted."
        )
