
from abc import ABC, abstractmethod

from django.core.exceptions import ValidationError
from django.db import transaction

from .services import record_attendance


class AttendanceProvider(ABC):
    """
    Common interface for all attendance providers.

    Future biometric device integrations must implement
    fetch_records().
    """

    @property
    @abstractmethod
    def source(self):
        pass

    @abstractmethod
    def fetch_records(self, start_date, end_date):
        """
        Return attendance records between the given dates.
        """
        pass


class ManualEntryProvider(AttendanceProvider):
    """
    Manual attendance provider.

    Accepts attendance records entered by an authorized user.
    """

    source = "MANUAL"

    def __init__(self, records=None):
        self.records = records or []

    def fetch_records(self, start_date, end_date):
        if start_date > end_date:
            raise ValidationError("Invalid attendance date range.")

        return [
            record
            for record in self.records
            if start_date <= record["attendance_date"] <= end_date
        ]


@transaction.atomic
def import_attendance(provider, start_date, end_date, recorded_by=None):
    """
    Import attendance records through the provider interface.

    The same function can support manual entry and future
    biometric device providers.
    """

    if not isinstance(provider, AttendanceProvider):
        raise ValidationError("Invalid attendance provider.")

    records = provider.fetch_records(start_date, end_date)

    imported_records = []

    for item in records:
        required_fields = (
            "employee",
            "attendance_date",
            "status",
        )

        for field in required_fields:
            if field not in item:
                raise ValidationError(
                    f"Missing required attendance field: {field}"
                )

        attendance = record_attendance(
            employee=item["employee"],
            attendance_date=item["attendance_date"],
            status=item["status"],
            source=provider.source,
            source_reference=item.get("source_reference", ""),
            remarks=item.get("remarks", ""),
            recorded_by=recorded_by,
        )

        imported_records.append(attendance)

    return imported_records
