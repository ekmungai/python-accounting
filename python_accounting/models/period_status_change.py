# models/period_status_change.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

"""
Represents a change of a Reporting Period's status.

"""
from sqlalchemy import Enum, ForeignKey, String, inspect
from sqlalchemy.orm import Mapped, mapped_column, relationship

from python_accounting.exceptions import PermanentRecordError
from python_accounting.mixins import IsolatingMixin
from python_accounting.models.base import Base
from python_accounting.models.reporting_period import ReportingPeriod


class PeriodStatusChange(IsolatingMixin, Base):
    """
    Records that the status of a Reporting Period changed, such as a closed one being
    reopened. Added by the session when the change is saved, and permanent: it can be
    neither changed nor deleted. `created_at` is the time of the change.
    """

    __tablename__ = "period_status_change"

    reporting_period_id: Mapped[int] = mapped_column(ForeignKey("reporting_period.id"))
    """(int): The id of the Reporting Period whose status changed."""
    from_status: Mapped[ReportingPeriod.Status] = mapped_column(
        Enum(ReportingPeriod.Status)
    )
    """(ReportingPeriod.Status): The status before the change."""
    to_status: Mapped[ReportingPeriod.Status] = mapped_column(
        Enum(ReportingPeriod.Status)
    )
    """(ReportingPeriod.Status): The status after the change."""
    reason: Mapped[str] = mapped_column(String(1000), nullable=True)
    """(`str`, optional): Why the status was changed."""
    changed_by_id: Mapped[int] = mapped_column(ForeignKey("user.id"), nullable=True)
    """(`int`, optional): The id of the User of the session that changed it."""

    # relationships
    reporting_period: Mapped["ReportingPeriod"] = relationship(
        foreign_keys=[reporting_period_id]
    )
    """(ReportingPeriod): The Reporting Period whose status changed."""
    changed_by: Mapped["User"] = relationship(foreign_keys=[changed_by_id])
    """(`User`, optional): The User of the session that changed it."""

    def __repr__(self) -> str:
        return (
            f"{self.reporting_period}: {self.from_status.name} to {self.to_status.name}"
        )

    def validate(self, _) -> None:
        """
        Refuses changing the record once it is saved.

        Args:
            session (Session): The accounting session to which the record belongs.

        Raises:
            PermanentRecordError: If the record is changed.

        Returns:
            None
        """
        if inspect(self).persistent:
            raise PermanentRecordError(self.__class__.__name__)

    def validate_delete(self, _) -> None:
        """
        Refuses deleting the record.

        Args:
            session (Session): The accounting session to which the record belongs.

        Raises:
            PermanentRecordError: Always.

        Returns:
            None
        """
        raise PermanentRecordError(self.__class__.__name__)
