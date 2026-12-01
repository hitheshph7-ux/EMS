
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase

from .providers import ManualEntryProvider, import_attendance


class AttendanceProviderTests(TestCase):

    def setUp(self):
        self.employee = SimpleNamespace(pk=1)
        self.recorded_by = SimpleNamespace(pk=1)

        self.records = [
            {
                "employee": self.employee,
                "attendance_date": date(2026, 11, 1),
                "status": "PRESENT",
                "source_reference": "DEVICE-001",
                "remarks": "First attendance",
            },
            {
                "employee": self.employee,
                "attendance_date": date(2026, 11, 5),
                "status": "ABSENT",
                "source_reference": "DEVICE-002",
                "remarks": "Second attendance",
            },
            {
                "employee": self.employee,
                "attendance_date": date(2026, 11, 15),
                "status": "PRESENT",
            },
        ]

    def test_manual_provider_filters_records_by_date(self):
        provider = ManualEntryProvider(self.records)

        result = provider.fetch_records(
            date(2026, 11, 1),
            date(2026, 11, 10),
        )

        self.assertEqual(len(result), 2)
        self.assertEqual(provider.source, "MANUAL")

    def test_manual_provider_rejects_invalid_date_range(self):
        provider = ManualEntryProvider(self.records)

        with self.assertRaises(ValidationError):
            provider.fetch_records(
                date(2026, 11, 10),
                date(2026, 11, 1),
            )

    @patch("leave_attendance.providers.record_attendance")
    def test_import_attendance_records(self, mock_record_attendance):
        provider = ManualEntryProvider(self.records[:2])

        mock_record_attendance.side_effect = [
            "record-one",
            "record-two",
        ]

        result = import_attendance(
            provider,
            date(2026, 11, 1),
            date(2026, 11, 10),
            recorded_by=self.recorded_by,
        )

        self.assertEqual(len(result), 2)
        self.assertEqual(result, ["record-one", "record-two"])
        self.assertEqual(mock_record_attendance.call_count, 2)

        mock_record_attendance.assert_any_call(
            employee=self.employee,
            attendance_date=date(2026, 11, 1),
            status="PRESENT",
            source="MANUAL",
            source_reference="DEVICE-001",
            remarks="First attendance",
            recorded_by=self.recorded_by,
        )

    def test_import_rejects_missing_required_fields(self):
        provider = ManualEntryProvider([
            {
                "employee": self.employee,
                "attendance_date": date(2026, 11, 1),
            }
        ])

        with self.assertRaises(ValidationError):
            import_attendance(
                provider,
                date(2026, 11, 1),
                date(2026, 11, 10),
                recorded_by=self.recorded_by,
            )
