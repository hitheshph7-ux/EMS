from datetime import date, timedelta
from decimal import Decimal
import threading
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase, TransactionTestCase

from rest_framework.test import APIClient

from societies.models import Society, SocietyType, District
from EMS.models import Employee, ServiceEvent, PayScale, RecruitmentRecord
from EMS.services import approve_event, submit_event

from .models import (
    LeaveType,
    LeaveTransaction,
    LeaveBalanceSnapshot,
    LeaveApplication,
    HolidayCalendar,
    AttendanceRecord,
)

from .services import (
    calculate_leave_balance,
    get_employee_leave_balances,
    rebuild_leave_balance_snapshot,
    add_leave_transaction,
    apply_leave,
    recommend_leave,
    sanction_leave,
    reject_leave,
    cancel_leave,
    create_lwa_service_event,
    get_district_holidays,
    is_district_holiday,
    get_employee_district,
    get_prefix_holidays,
    get_suffix_holidays,
    get_leave_period_holidays,
    record_attendance,
    process_year_end_lapse,
    process_leave_accrual,
    process_year_end,
)
from .test_providers import AttendanceProviderTests


class LeaveAttendanceProviderTests(AttendanceProviderTests):
    """Subclassed to ensure standard test runner discovery finds all provider tests."""
    pass


User = get_user_model()


def create_approved_appointment(employee, effective_date, actor):
    payscale, _ = PayScale.objects.get_or_create(
        code=f"SCALE_{employee.pk}",
        defaults={
            "min_pay": Decimal("10000.00"),
            "max_pay": Decimal("50000.00"),
            "revision_order": 1,
            "effective_date": date(2020, 1, 1),
        },
    )
    appointment = ServiceEvent.objects.create(
        employee_cen=employee.cen,
        event_type="APPOINTMENT",
        effective_date=effective_date,
        payload={
            "pay_scale_id": payscale.pk,
            "pay_amount": "20000.00",
            "society_cen": str(employee.society),
        },
        created_by=actor,
    )
    submit_event(appointment, actor=actor)
    approve_event(appointment, actor=actor)
    return appointment


class LeaveAttendanceTestCase(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser",
            password="testpassword123",
        )

        self.district = District.objects.create(
            name="Test District",
        )

        self.society_type = SocietyType.objects.create(
            name="Primary Society",
        )

        self.society = Society.objects.create(
            registration_number="TEST001",
            name="Test Society",
            address="Test Address",
            society_type=self.society_type,
            district=self.district,
        )

        self.employee = Employee.objects.create(
            society="TEST001",
            full_name="Test Employee",
            date_of_birth=date(1995, 5, 10),
            gender="MALE",
            mobile="9876543210",
        )

        self.leave_type = LeaveType.objects.create(
            code="CL",
            name="Casual Leave",
            accrual_method="NONE",
            accrual_rate=0,
            lapses_at_year_end=False,
        )

        self.lwa_type = LeaveType.objects.create(
            code="LWA",
            name="Leave Without Allowance",
            accrual_method="NONE",
            accrual_rate=0,
            lapses_at_year_end=False,
        )

    # -----------------------------------------------------
    # 1. LEAVE BALANCE TESTS
    # -----------------------------------------------------

    def test_leave_balance_calculation(self):
        LeaveTransaction.objects.create(
            employee=self.employee,
            leave_type=self.leave_type,
            transaction_type="OPENING_BALANCE",
            days=Decimal("10.00"),
            effective_date=date(2026, 1, 1),
        )

        LeaveTransaction.objects.create(
            employee=self.employee,
            leave_type=self.leave_type,
            transaction_type="DEBIT",
            days=Decimal("2.00"),
            effective_date=date(2026, 2, 1),
        )

        balance = calculate_leave_balance(
            self.employee,
            self.leave_type,
            date(2026, 12, 31),
        )

        self.assertEqual(balance, Decimal("8.00"))

    def test_leave_transaction_rejects_insufficient_balance(self):
        with self.assertRaises(ValidationError):
            add_leave_transaction(
                employee=self.employee,
                leave_type=self.leave_type,
                transaction_type="DEBIT",
                days=Decimal("5.00"),
                effective_date=date(2026, 1, 1),
                created_by=self.user,
            )

    # -----------------------------------------------------
    # 2. LEAVE APPLICATION TESTS
    # -----------------------------------------------------

    def test_apply_leave(self):
        application = apply_leave(
            employee=self.employee,
            leave_type=self.leave_type,
            from_date=date(2026, 12, 10),
            to_date=date(2026, 12, 11),
            days=Decimal("2.00"),
            reason="Personal work",
        )

        self.assertEqual(application.status, "APPLIED")
        self.assertEqual(application.employee, self.employee)

    def test_recommend_leave(self):
        application = apply_leave(
            self.employee,
            self.leave_type,
            date(2026, 12, 10),
            date(2026, 12, 10),
            Decimal("1.00"),
            "Personal work",
        )

        application = recommend_leave(application, self.user)

        self.assertEqual(application.status, "RECOMMENDED")
        self.assertEqual(application.recommended_by, self.user)

    def test_reject_leave(self):
        application = apply_leave(
            self.employee,
            self.leave_type,
            date(2026, 12, 10),
            date(2026, 12, 10),
            Decimal("1.00"),
            "Personal work",
        )

        application = reject_leave(application)

        self.assertEqual(application.status, "REJECTED")

    def test_cancel_leave(self):
        application = apply_leave(
            self.employee,
            self.leave_type,
            date(2026, 12, 10),
            date(2026, 12, 10),
            Decimal("1.00"),
            "Personal work",
        )

        application = cancel_leave(application)

        self.assertEqual(application.status, "CANCELLED")

    # -----------------------------------------------------
    # 3. LEAVE SANCTION TESTS
    # -----------------------------------------------------

    def test_sanction_leave_and_debit_balance(self):
        add_leave_transaction(
            employee=self.employee,
            leave_type=self.leave_type,
            transaction_type="OPENING_BALANCE",
            days=Decimal("10.00"),
            effective_date=date(2026, 1, 1),
        )

        application = apply_leave(
            self.employee,
            self.leave_type,
            date(2026, 12, 10),
            date(2026, 12, 11),
            Decimal("2.00"),
            "Personal work",
        )

        application = recommend_leave(application, self.user)

        application = sanction_leave(
            application,
            sanctioned_by=self.user,
            sanctioning_authority=self.user,
            order_number="ORDER001",
        )

        self.assertEqual(application.status, "SANCTIONED")

        balance = calculate_leave_balance(
            self.employee,
            self.leave_type,
            date(2026, 12, 31),
        )

        self.assertEqual(balance, Decimal("8.00"))

    def test_overlapping_sanctioned_leave_is_rejected_by_service(self):
        add_leave_transaction(
            employee=self.employee,
            leave_type=self.leave_type,
            transaction_type="OPENING_BALANCE",
            days=Decimal("10.00"),
            effective_date=date(2026, 12, 1),
            reference="TEST_OPENING_BALANCE",
            remarks="Opening balance for overlap test",
            created_by=self.user,
        )

        first = apply_leave(
            self.employee,
            self.leave_type,
            date(2026, 12, 10),
            date(2026, 12, 12),
            Decimal("3.00"),
            "First leave",
        )

        recommend_leave(first, self.user)

        sanction_leave(
            first,
            sanctioned_by=self.user,
            sanctioning_authority=self.user,
            order_number="TEST-ORDER-001",
        )

        second = apply_leave(
            self.employee,
            self.leave_type,
            date(2026, 12, 11),
            date(2026, 12, 13),
            Decimal("3.00"),
            "Overlapping leave",
        )

        recommend_leave(second, self.user)

        with self.assertRaises(ValidationError):
            sanction_leave(
                second,
                sanctioned_by=self.user,
                sanctioning_authority=self.user,
                order_number="TEST-ORDER-002",
            )

    def test_database_prevents_overlapping_sanctioned_leave(self):
        LeaveApplication.objects.create(
            employee=self.employee,
            leave_type=self.leave_type,
            from_date=date(2026, 12, 10),
            to_date=date(2026, 12, 12),
            days=Decimal("3.00"),
            reason="First sanctioned leave",
            status="SANCTIONED",
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                LeaveApplication.objects.create(
                    employee=self.employee,
                    leave_type=self.leave_type,
                    from_date=date(2026, 12, 11),
                    to_date=date(2026, 12, 13),
                    days=Decimal("3.00"),
                    reason="Overlapping sanctioned leave",
                    status="SANCTIONED",
                )

    # -----------------------------------------------------
    # 4. LWA SERVICE BOOK INTEGRATION
    # -----------------------------------------------------

    @patch("leave_attendance.services.approve_event")
    @patch("leave_attendance.services.submit_event")
    def test_lwa_service_book_event_creation(
        self,
        mock_submit,
        mock_approve,
    ):
        application = apply_leave(
            self.employee,
            self.lwa_type,
            date(2026, 12, 10),
            date(2026, 12, 15),
            Decimal("6.00"),
            "Leave without allowance",
        )

        event = create_lwa_service_event(
            application,
            self.user,
        )

        self.assertIsNotNone(event)
        self.assertEqual(event.event_type, "LEAVE")
        self.assertEqual(event.employee_cen, self.employee.cen)

        self.assertEqual(
            event.effective_date,
            application.from_date,
        )

        self.assertEqual(
            event.payload["start_date"],
            "2026-12-10",
        )

        self.assertEqual(
            event.payload["end_date"],
            "2026-12-15",
        )

        mock_submit.assert_called_once()
        mock_approve.assert_called_once()

    # -----------------------------------------------------
    # 5. HOLIDAY CALENDAR TESTS
    # -----------------------------------------------------

    def test_create_and_get_district_holiday(self):
        holiday = HolidayCalendar.objects.create(
            district=self.district,
            name="Test Holiday",
            holiday_date=date(2026, 12, 25),
            description="Test public holiday",
        )

        holidays = get_district_holidays(
            self.district,
            2026,
        )

        self.assertEqual(holidays.count(), 1)
        self.assertEqual(holidays.first(), holiday)

    def test_check_district_holiday(self):
        HolidayCalendar.objects.create(
            district=self.district,
            name="Test Holiday",
            holiday_date=date(2026, 12, 25),
        )

        result = is_district_holiday(
            self.district,
            date(2026, 12, 25),
        )

        self.assertTrue(result)

    # -----------------------------------------------------
    # 6. ATTENDANCE TESTS
    # -----------------------------------------------------

    def test_record_manual_attendance(self):
        record = record_attendance(
            employee=self.employee,
            attendance_date=date(2026, 12, 1),
            status="PRESENT",
            source="MANUAL",
            recorded_by=self.user,
        )

        self.assertEqual(record.status, "PRESENT")
        self.assertEqual(record.source, "MANUAL")

    def test_update_existing_attendance(self):
        record_attendance(
            employee=self.employee,
            attendance_date=date(2026, 12, 1),
            status="PRESENT",
        )

        updated_record = record_attendance(
            employee=self.employee,
            attendance_date=date(2026, 12, 1),
            status="ABSENT",
        )

        self.assertEqual(
            AttendanceRecord.objects.filter(
                employee=self.employee,
                attendance_date=date(2026, 12, 1),
            ).count(),
            1,
        )

        self.assertEqual(updated_record.status, "ABSENT")

    # -----------------------------------------------------
    # 7. YEAR-END LEAVE LAPSE TESTS
    # -----------------------------------------------------

    def test_year_end_leave_lapse(self):
        lapse_type = LeaveType.objects.create(
            code="EL",
            name="Earned Leave",
            accrual_method="NONE",
            accrual_rate=0,
            lapses_at_year_end=True,
        )

        add_leave_transaction(
            employee=self.employee,
            leave_type=lapse_type,
            transaction_type="OPENING_BALANCE",
            days=Decimal("10.00"),
            effective_date=date(2026, 1, 1),
        )

        processed = process_year_end_lapse(
            self.employee,
            2026,
            self.user,
        )

        self.assertEqual(len(processed), 1)
        self.assertEqual(processed[0].days, Decimal("10.00"))

        balance = calculate_leave_balance(
            self.employee,
            lapse_type,
            date(2026, 12, 31),
        )

        self.assertEqual(balance, Decimal("0.00"))

    def test_year_end_lapse_is_idempotent(self):
        lapse_type = LeaveType.objects.create(
            code="EL",
            name="Earned Leave",
            accrual_method="NONE",
            accrual_rate=0,
            lapses_at_year_end=True,
        )

        add_leave_transaction(
            employee=self.employee,
            leave_type=lapse_type,
            transaction_type="OPENING_BALANCE",
            days=Decimal("10.00"),
            effective_date=date(2026, 1, 1),
        )

        first_run = process_year_end_lapse(
            self.employee,
            2026,
            self.user,
        )

        second_run = process_year_end_lapse(
            self.employee,
            2026,
            self.user,
        )

        self.assertEqual(len(first_run), 1)
        self.assertEqual(len(second_run), 0)

        lapse_count = LeaveTransaction.objects.filter(
            employee=self.employee,
            leave_type=lapse_type,
            transaction_type="LAPSE",
        ).count()

        self.assertEqual(lapse_count, 1)


# =========================================================
# COMPREHENSIVE TEST SUITE FOR REMAINING MODULE 4 SCOPE
# =========================================================

class LeaveBalanceComprehensiveTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="baluser", password="password123")
        self.district = District.objects.create(name="District Bal")
        self.society_type = SocietyType.objects.create(name="Primary Type")
        self.society = Society.objects.create(
            registration_number="BAL001",
            name="Bal Society",
            district=self.district,
            society_type=self.society_type,
        )
        self.employee = Employee.objects.create(
            society="BAL001",
            full_name="Balance Test Employee",
            date_of_birth=date(1990, 1, 1),
            gender="MALE",
            mobile="9800000001",
        )
        self.leave_type = LeaveType.objects.create(
            code="EL",
            name="Earned Leave",
            accrual_method="NONE",
            accrual_rate=0,
        )

    def test_all_transaction_types(self):
        # 1. OPENING_BALANCE: +20
        add_leave_transaction(
            self.employee, self.leave_type, "OPENING_BALANCE",
            Decimal("20.00"), date(2026, 1, 1), created_by=self.user,
        )
        self.assertEqual(calculate_leave_balance(self.employee, self.leave_type, date(2026, 1, 1)), Decimal("20.00"))

        # 2. CREDIT: +10
        add_leave_transaction(
            self.employee, self.leave_type, "CREDIT",
            Decimal("10.00"), date(2026, 2, 1), created_by=self.user,
        )
        self.assertEqual(calculate_leave_balance(self.employee, self.leave_type, date(2026, 2, 1)), Decimal("30.00"))

        # 3. DEBIT: -5
        add_leave_transaction(
            self.employee, self.leave_type, "DEBIT",
            Decimal("5.00"), date(2026, 3, 1), created_by=self.user,
        )
        self.assertEqual(calculate_leave_balance(self.employee, self.leave_type, date(2026, 3, 1)), Decimal("25.00"))

        # 4. ENCASHMENT: -4
        add_leave_transaction(
            self.employee, self.leave_type, "ENCASHMENT",
            Decimal("4.00"), date(2026, 4, 1), created_by=self.user,
        )
        self.assertEqual(calculate_leave_balance(self.employee, self.leave_type, date(2026, 4, 1)), Decimal("21.00"))

        # 5. LAPSE: -6
        add_leave_transaction(
            self.employee, self.leave_type, "LAPSE",
            Decimal("6.00"), date(2026, 5, 1), created_by=self.user,
        )
        self.assertEqual(calculate_leave_balance(self.employee, self.leave_type, date(2026, 5, 1)), Decimal("15.00"))

    def test_rebuild_leave_balance_snapshot(self):
        add_leave_transaction(
            self.employee, self.leave_type, "OPENING_BALANCE",
            Decimal("25.00"), date(2026, 1, 1), created_by=self.user,
        )
        add_leave_transaction(
            self.employee, self.leave_type, "DEBIT",
            Decimal("5.00"), date(2026, 2, 1), created_by=self.user,
        )

        snapshots = rebuild_leave_balance_snapshot(self.employee, as_of_date=date(2026, 3, 1))
        self.assertGreaterEqual(len(snapshots), 1)

        snapshot = LeaveBalanceSnapshot.objects.get(employee=self.employee, leave_type=self.leave_type)
        self.assertEqual(snapshot.balance, Decimal("20.00"))
        self.assertEqual(snapshot.as_of_date, date(2026, 3, 1))

    def test_five_year_history_ten_dates(self):
        """
        Verify a 5-year transaction history (2022 to 2026) with all 5 transaction types.
        Compare system balances against hand-calculated values on 10 exact dates.
        """
        transactions = [
            # 2022
            (date(2022, 1, 1), "OPENING_BALANCE", Decimal("15.00")),
            (date(2022, 3, 15), "DEBIT", Decimal("3.00")),
            (date(2022, 7, 1), "CREDIT", Decimal("5.00")),
            (date(2022, 10, 10), "ENCASHMENT", Decimal("2.00")),
            (date(2022, 12, 31), "LAPSE", Decimal("5.00")),
            # 2023
            (date(2023, 1, 1), "CREDIT", Decimal("10.00")),
            (date(2023, 4, 20), "DEBIT", Decimal("4.00")),
            (date(2023, 8, 15), "DEBIT", Decimal("2.00")),
            (date(2023, 12, 31), "LAPSE", Decimal("4.00")),
            # 2024
            (date(2024, 1, 1), "CREDIT", Decimal("12.00")),
            (date(2024, 6, 1), "ENCASHMENT", Decimal("5.00")),
            (date(2024, 9, 10), "DEBIT", Decimal("3.00")),
            # 2025
            (date(2025, 1, 1), "CREDIT", Decimal("10.00")),
            (date(2025, 5, 5), "DEBIT", Decimal("6.00")),
            (date(2025, 11, 20), "DEBIT", Decimal("3.00")),
            # 2026
            (date(2026, 1, 1), "CREDIT", Decimal("10.00")),
            (date(2026, 2, 14), "DEBIT", Decimal("2.50")),
            (date(2026, 4, 30), "ENCASHMENT", Decimal("2.50")),
        ]

        for d, tx_type, amount in transactions:
            add_leave_transaction(
                self.employee, self.leave_type, tx_type,
                amount, d, created_by=self.user,
            )

        test_cases = [
            (date(2022, 1, 1), Decimal("15.00")),
            (date(2022, 3, 31), Decimal("12.00")),
            (date(2022, 7, 31), Decimal("17.00")),
            (date(2022, 12, 31), Decimal("10.00")),
            (date(2023, 5, 1), Decimal("16.00")),
            (date(2023, 12, 31), Decimal("10.00")),
            (date(2024, 6, 30), Decimal("17.00")),
            (date(2025, 6, 1), Decimal("18.00")),
            (date(2025, 12, 31), Decimal("15.00")),
            (date(2026, 5, 1), Decimal("20.00")),
        ]

        for as_of, expected in test_cases:
            actual = calculate_leave_balance(self.employee, self.leave_type, as_of)
            self.assertEqual(
                actual, expected,
                f"Mismatch on {as_of}: expected {expected}, got {actual}"
            )


class LeaveApplicationWorkflowValidationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="wfuser", password="password123")
        self.district = District.objects.create(name="District WF")
        self.society_type = SocietyType.objects.create(name="Primary Type WF")
        self.society = Society.objects.create(
            registration_number="WF001",
            name="WF Society",
            district=self.district,
            society_type=self.society_type,
        )
        self.employee = Employee.objects.create(
            society="WF001",
            full_name="Workflow Employee",
            date_of_birth=date(1992, 3, 15),
            gender="FEMALE",
            mobile="9800000002",
            status="ACTIVE",
        )
        self.cl_type = LeaveType.objects.create(code="CL", name="Casual Leave")
        self.commuted_type = LeaveType.objects.create(code="COMMUTED", name="Commuted Leave")

        add_leave_transaction(
            self.employee, self.cl_type, "OPENING_BALANCE",
            Decimal("15.00"), date(2026, 1, 1), created_by=self.user,
        )

    def test_half_day_leave_valid_and_invalid(self):
        # Valid FIRST_HALF
        app1 = apply_leave(
            self.employee, self.cl_type,
            date(2026, 8, 1), date(2026, 8, 1), Decimal("0.50"),
            "First half appointment", is_half_day=True, half_day_session="FIRST_HALF",
        )
        self.assertEqual(app1.is_half_day, True)
        self.assertEqual(app1.half_day_session, "FIRST_HALF")

        # Valid SECOND_HALF
        app2 = apply_leave(
            self.employee, self.cl_type,
            date(2026, 8, 2), date(2026, 8, 2), Decimal("0.50"),
            "Second half personal work", is_half_day=True, half_day_session="SECOND_HALF",
        )
        self.assertEqual(app2.is_half_day, True)
        self.assertEqual(app2.half_day_session, "SECOND_HALF")

        # Invalid: days != 0.50
        with self.assertRaises(ValidationError):
            apply_leave(
                self.employee, self.cl_type,
                date(2026, 8, 3), date(2026, 8, 3), Decimal("1.00"),
                "Invalid half day", is_half_day=True, half_day_session="FIRST_HALF",
            )

        # Invalid: missing session
        with self.assertRaises(ValidationError):
            apply_leave(
                self.employee, self.cl_type,
                date(2026, 8, 4), date(2026, 8, 4), Decimal("0.50"),
                "Invalid half day session", is_half_day=True, half_day_session=None,
            )

    def test_invalid_date_range(self):
        with self.assertRaises(ValidationError):
            apply_leave(
                self.employee, self.cl_type,
                date(2026, 8, 10), date(2026, 8, 5), Decimal("1.00"), "Reversed dates",
            )

        with self.assertRaises(ValidationError):
            apply_leave(
                self.employee, self.cl_type,
                date(2026, 8, 10), date(2026, 8, 12), Decimal("-1.00"), "Negative days",
            )

    def test_leave_before_joining_date(self):
        create_approved_appointment(self.employee, date(2026, 6, 1), self.user)

        with self.assertRaises(ValidationError):
            apply_leave(
                self.employee, self.cl_type,
                date(2026, 5, 1), date(2026, 5, 3), Decimal("3.00"), "Prior to appointment",
            )

    def test_leave_after_retirement(self):
        self.employee.status = "RETIRED"
        self.employee.save()

        with self.assertRaises(ValidationError):
            apply_leave(
                self.employee, self.cl_type,
                date(2026, 9, 1), date(2026, 9, 3), Decimal("3.00"), "Post retirement",
            )

    def test_commuted_leave_on_medical_grounds(self):
        # Commuted leave without medical grounds / reason fails
        with self.assertRaises(ValidationError):
            apply_leave(
                self.employee, self.commuted_type,
                date(2026, 7, 1), date(2026, 7, 2), Decimal("2.00"), "",
            )

        # Commuted leave with medical grounds succeeds
        app = apply_leave(
            self.employee, self.commuted_type,
            date(2026, 7, 1), date(2026, 7, 2), Decimal("2.00"), "Medical hospitalization",
        )
        self.assertEqual(app.status, "APPLIED")

    def test_holiday_handling_prefix_suffix_period(self):
        HolidayCalendar.objects.create(
            district=self.district,
            name="Gandhi Jayanti",
            holiday_date=date(2026, 10, 2),
        )
        HolidayCalendar.objects.create(
            district=self.district,
            name="District Special Holiday",
            holiday_date=date(2026, 10, 5),
        )

        prefix = get_prefix_holidays(self.district, date(2026, 10, 6))
        self.assertIn(date(2026, 10, 5), prefix)

        suffix = get_suffix_holidays(self.district, date(2026, 10, 1))
        self.assertIn(date(2026, 10, 2), suffix)

        period_holidays = get_leave_period_holidays(self.district, date(2026, 10, 1), date(2026, 10, 7))
        self.assertEqual(period_holidays.count(), 2)

    def test_cancel_sanctioned_leave_refunds_balance(self):
        app = apply_leave(
            self.employee, self.cl_type,
            date(2026, 8, 10), date(2026, 8, 11), Decimal("2.00"), "Trip",
        )
        recommend_leave(app, self.user)
        sanction_leave(app, self.user, order_number="ORD-REFUND")

        self.assertEqual(calculate_leave_balance(self.employee, self.cl_type), Decimal("13.00"))

        cancel_leave(app, cancelled_by=self.user)
        app.refresh_from_db()
        self.assertEqual(app.status, "CANCELLED")

        self.assertEqual(calculate_leave_balance(self.employee, self.cl_type), Decimal("15.00"))


class LWAServiceBookIntegrationComprehensiveTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="lwauser", password="password123")
        self.district = District.objects.create(name="District LWA")
        self.society_type = SocietyType.objects.create(name="Primary Type LWA")
        self.society = Society.objects.create(
            registration_number="LWA001",
            name="LWA Society",
            district=self.district,
            society_type=self.society_type,
        )
        self.employee = Employee.objects.create(
            society="LWA001",
            full_name="LWA Employee",
            date_of_birth=date(1991, 5, 20),
            gender="MALE",
            mobile="9800000003",
            status="ACTIVE",
        )
        self.lwa_type = LeaveType.objects.create(
            code="LWA",
            name="Leave Without Allowance",
        )
        create_approved_appointment(self.employee, date(2026, 1, 1), self.user)

    def test_lwa_sanction_creates_and_approves_service_event(self):
        app = apply_leave(
            self.employee, self.lwa_type,
            date(2026, 9, 1), date(2026, 9, 10), Decimal("10.00"), "Higher studies",
        )
        recommend_leave(app, self.user)
        sanction_leave(app, self.user, order_number="LWA-ORD-01")

        app.refresh_from_db()
        self.assertEqual(app.status, "SANCTIONED")

        event = ServiceEvent.objects.filter(
            employee_cen=self.employee.cen,
            event_type="LEAVE",
            effective_date=date(2026, 9, 1),
        ).first()

        self.assertIsNotNone(event)
        self.assertEqual(event.status, "APPROVED")
        self.assertEqual(event.payload["start_date"], "2026-09-01")
        self.assertEqual(event.payload["end_date"], "2026-09-10")
        self.assertEqual(event.payload["leave_type"], "LWA")

    def test_lwa_duplicate_event_prevention(self):
        app = apply_leave(
            self.employee, self.lwa_type,
            date(2026, 9, 1), date(2026, 9, 5), Decimal("5.00"), "LWA first",
        )
        create_lwa_service_event(app, actor=self.user)

        with self.assertRaises(ValidationError):
            create_lwa_service_event(app, actor=self.user)

    @patch("leave_attendance.services.approve_event")
    def test_lwa_transaction_safety_on_service_book_failure(self, mock_approve):
        mock_approve.side_effect = ValidationError("Module 3 approval failed")

        app = apply_leave(
            self.employee, self.lwa_type,
            date(2026, 9, 1), date(2026, 9, 5), Decimal("5.00"), "Failure test",
        )
        recommend_leave(app, self.user)

        with self.assertRaises(ValidationError):
            sanction_leave(app, self.user, order_number="FAIL-01")

        app.refresh_from_db()
        self.assertEqual(app.status, "RECOMMENDED")
        self.assertEqual(
            LeaveTransaction.objects.filter(
                employee=self.employee, leave_type=self.lwa_type, transaction_type="DEBIT"
            ).count(),
            0,
        )


class AttendanceManagementComprehensiveTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="attuser", password="password123", is_staff=True)
        self.district = District.objects.create(name="District Att")
        self.society_type = SocietyType.objects.create(name="Primary Type Att")
        self.society = Society.objects.create(
            registration_number="SOC_ATT",
            name="Attendance Society",
            district=self.district,
            society_type=self.society_type,
        )
        self.other_society = Society.objects.create(
            registration_number="SOC_OTHER",
            name="Other Society",
            district=self.district,
            society_type=self.society_type,
        )
        self.emp1 = Employee.objects.create(
            society="SOC_ATT",
            full_name="Att Employee 1",
            date_of_birth=date(1990, 1, 1),
            gender="MALE",
            mobile="9800000010",
        )
        self.emp2 = Employee.objects.create(
            society="SOC_ATT",
            full_name="Att Employee 2",
            date_of_birth=date(1992, 2, 2),
            gender="FEMALE",
            mobile="9800000011",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_unique_employee_attendance_date_constraint(self):
        AttendanceRecord.objects.create(
            employee=self.emp1,
            attendance_date=date(2026, 11, 1),
            status="PRESENT",
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                AttendanceRecord.objects.create(
                    employee=self.emp1,
                    attendance_date=date(2026, 11, 1),
                    status="ABSENT",
                )

    def test_bulk_attendance_valid(self):
        payload = {
            "society": "SOC_ATT",
            "attendance_date": "2026-11-02",
            "records": [
                {"employee_cen": self.emp1.cen, "status": "PRESENT", "remarks": "On time"},
                {"employee_cen": self.emp2.cen, "status": "HALF_DAY", "remarks": "Late"},
            ],
        }
        response = self.client.post("/api/attendance/bulk", payload, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(response.data), 2)
        self.assertEqual(AttendanceRecord.objects.filter(attendance_date="2026-11-02").count(), 2)

    def test_bulk_attendance_invalid_employee(self):
        payload = {
            "society": "SOC_ATT",
            "attendance_date": "2026-11-03",
            "records": [
                {"employee_cen": "NON_EXISTENT_CEN", "status": "PRESENT"},
            ],
        }
        response = self.client.post("/api/attendance/bulk", payload, format="json")
        self.assertEqual(response.status_code, 400)

    def test_bulk_attendance_wrong_society(self):
        wrong_emp = Employee.objects.create(
            society="SOC_OTHER",
            full_name="Wrong Society Emp",
            date_of_birth=date(1993, 3, 3),
            gender="MALE",
            mobile="9800000012",
        )
        payload = {
            "society": "SOC_ATT",
            "attendance_date": "2026-11-04",
            "records": [
                {"employee_cen": wrong_emp.cen, "status": "PRESENT"},
            ],
        }
        response = self.client.post("/api/attendance/bulk", payload, format="json")
        self.assertEqual(response.status_code, 400)

    def test_bulk_attendance_duplicate_employee(self):
        payload = {
            "society": "SOC_ATT",
            "attendance_date": "2026-11-05",
            "records": [
                {"employee_cen": self.emp1.cen, "status": "PRESENT"},
                {"employee_cen": self.emp1.cen, "status": "ABSENT"},
            ],
        }
        response = self.client.post("/api/attendance/bulk", payload, format="json")
        self.assertEqual(response.status_code, 400)

    def test_bulk_attendance_invalid_status(self):
        payload = {
            "society": "SOC_ATT",
            "attendance_date": "2026-11-06",
            "records": [
                {"employee_cen": self.emp1.cen, "status": "NOT_A_STATUS"},
            ],
        }
        response = self.client.post("/api/attendance/bulk", payload, format="json")
        self.assertEqual(response.status_code, 400)

    def test_bulk_attendance_atomic_rollback(self):
        payload = {
            "society": "SOC_ATT",
            "attendance_date": "2026-11-07",
            "records": [
                {"employee_cen": self.emp1.cen, "status": "PRESENT"},
                {"employee_cen": "INVALID_CEN", "status": "PRESENT"},
            ],
        }
        response = self.client.post("/api/attendance/bulk", payload, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            AttendanceRecord.objects.filter(employee=self.emp1, attendance_date="2026-11-07").count(),
            0,
        )


class YearEndProcessingComprehensiveTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="yeuser", password="password123")
        self.district = District.objects.create(name="District YE")
        self.society_type = SocietyType.objects.create(name="Primary Type YE")
        self.society = Society.objects.create(
            registration_number="YE001",
            name="YE Society",
            district=self.district,
            society_type=self.society_type,
        )
        self.employee = Employee.objects.create(
            society="YE001",
            full_name="YearEnd Employee",
            date_of_birth=date(1990, 6, 15),
            gender="MALE",
            mobile="9800000020",
            status="ACTIVE",
        )
        create_approved_appointment(self.employee, date(2026, 1, 1), self.user)

        self.cl_type = LeaveType.objects.create(
            code="CL", name="Casual Leave",
            accrual_method="NONE", lapses_at_year_end=True,
        )
        self.el_type = LeaveType.objects.create(
            code="EL", name="Earned Leave",
            accrual_method="DUTY_PERIOD", accrual_rate=Decimal("30.00"),
            maximum_accumulation=Decimal("300.00"), lapses_at_year_end=False,
        )
        self.hpl_type = LeaveType.objects.create(
            code="HPL", name="Half Pay Leave",
            accrual_method="YEARLY", accrual_rate=Decimal("20.00"),
            maximum_accumulation=Decimal("180.00"), lapses_at_year_end=False,
        )
        self.lwa_type = LeaveType.objects.create(
            code="LWA", name="Leave Without Allowance",
        )

    def test_earned_leave_accrual_with_lwa_reduction(self):
        LeaveApplication.objects.create(
            employee=self.employee,
            leave_type=self.lwa_type,
            from_date=date(2026, 6, 1),
            to_date=date(2026, 7, 6), # 36 days
            days=Decimal("36.00"),
            reason="LWA period",
            status="SANCTIONED",
        )

        tx = process_leave_accrual(
            self.employee, self.el_type,
            date(2026, 1, 1), date(2026, 12, 31),
            created_by=self.user,
        )
        self.assertIsNotNone(tx)
        self.assertEqual(tx.days, Decimal("27.04"))

    def test_half_pay_leave_credited_separately(self):
        hpl_tx = process_leave_accrual(
            self.employee, self.hpl_type,
            date(2026, 1, 1), date(2026, 12, 31),
            created_by=self.user,
        )
        self.assertIsNotNone(hpl_tx)
        self.assertEqual(hpl_tx.days, Decimal("20.00"))

    def test_complete_year_end_processing_is_idempotent(self):
        add_leave_transaction(
            self.employee, self.cl_type, "OPENING_BALANCE",
            Decimal("10.00"), date(2026, 1, 1), created_by=self.user,
        )

        first_summary = process_year_end(self.employee, 2026, created_by=self.user)
        self.assertEqual(len(first_summary["lapse_transactions"]), 1)
        self.assertEqual(len(first_summary["accrual_transactions"]), 2)

        cl_bal_1 = calculate_leave_balance(self.employee, self.cl_type, date(2026, 12, 31))
        el_bal_1 = calculate_leave_balance(self.employee, self.el_type, date(2026, 12, 31))
        hpl_bal_1 = calculate_leave_balance(self.employee, self.hpl_type, date(2026, 12, 31))

        self.assertEqual(cl_bal_1, Decimal("0.00"))
        self.assertEqual(el_bal_1, Decimal("30.00"))
        self.assertEqual(hpl_bal_1, Decimal("20.00"))

        second_summary = process_year_end(self.employee, 2026, created_by=self.user)
        self.assertEqual(len(second_summary["lapse_transactions"]), 0)
        self.assertEqual(len(second_summary["accrual_transactions"]), 0)

        cl_bal_2 = calculate_leave_balance(self.employee, self.cl_type, date(2026, 12, 31))
        el_bal_2 = calculate_leave_balance(self.employee, self.el_type, date(2026, 12, 31))
        hpl_bal_2 = calculate_leave_balance(self.employee, self.hpl_type, date(2026, 12, 31))

        self.assertEqual(cl_bal_2, cl_bal_1)
        self.assertEqual(el_bal_2, el_bal_1)
        self.assertEqual(hpl_bal_2, hpl_bal_1)


class ConcurrentOverlappingSanctionsTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="concuser", password="password123")
        self.district = District.objects.create(name="District Conc")
        self.society_type = SocietyType.objects.create(name="Primary Type Conc")
        self.society = Society.objects.create(
            registration_number="CONC001",
            name="Conc Society",
            district=self.district,
            society_type=self.society_type,
        )
        self.employee = Employee.objects.create(
            society="CONC001",
            full_name="Concurrent Employee",
            date_of_birth=date(1992, 1, 1),
            gender="MALE",
            mobile="9800000030",
        )
        self.leave_type = LeaveType.objects.create(code="CL", name="Casual Leave")
        add_leave_transaction(
            self.employee, self.leave_type, "OPENING_BALANCE",
            Decimal("20.00"), date(2026, 1, 1), created_by=self.user,
        )

    def test_concurrent_overlapping_sanctions_database_rejection(self):
        app1 = apply_leave(
            self.employee, self.leave_type,
            date(2026, 11, 10), date(2026, 11, 14), Decimal("5.00"), "First leave",
        )
        recommend_leave(app1, self.user)

        app2 = apply_leave(
            self.employee, self.leave_type,
            date(2026, 11, 12), date(2026, 11, 16), Decimal("5.00"), "Overlapping leave",
        )
        recommend_leave(app2, self.user)

        results = [None, None]

        def attempt_sanction(app_id, index):
            from django.db import connection
            try:
                app = LeaveApplication.objects.get(pk=app_id)
                sanction_leave(app, sanctioned_by=self.user, order_number=f"ORD-{index}")
                results[index] = "SUCCESS"
            except Exception as exc:
                results[index] = exc
            finally:
                connection.close()

        t1 = threading.Thread(target=attempt_sanction, args=(app1.pk, 0))
        t2 = threading.Thread(target=attempt_sanction, args=(app2.pk, 1))

        t1.start()
        t2.start()
        t1.join()
        t2.join()

        successes = [r for r in results if r == "SUCCESS"]
        errors = [r for r in results if isinstance(r, Exception)]

        self.assertLessEqual(len(successes), 1)
        self.assertGreaterEqual(len(errors), 1)

        sanctioned_count = LeaveApplication.objects.filter(
            employee=self.employee, status="SANCTIONED"
        ).count()
        self.assertEqual(sanctioned_count, 1)


class LeaveAttendanceAPIComprehensiveTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="apiadmin", password="password123", is_staff=True
        )
        self.district = District.objects.create(name="District API")
        self.society_type = SocietyType.objects.create(name="Primary Type API")
        self.society = Society.objects.create(
            registration_number="API_SOC",
            name="API Society",
            district=self.district,
            society_type=self.society_type,
        )
        self.employee = Employee.objects.create(
            society="API_SOC",
            full_name="API Employee",
            date_of_birth=date(1993, 4, 10),
            gender="FEMALE",
            mobile="9800000040",
            status="ACTIVE",
        )
        self.cl_type = LeaveType.objects.create(code="CL", name="Casual Leave", lapses_at_year_end=True)
        self.el_type = LeaveType.objects.create(code="EL", name="Earned Leave")

        add_leave_transaction(
            self.employee, self.cl_type, "OPENING_BALANCE",
            Decimal("12.00"), date(2026, 1, 1), created_by=self.user,
        )

        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    # 1. GET /api/employees/{cen}/leave-balance?as_of=2026-03-31
    def test_api_leave_balance(self):
        url = f"/api/employees/{self.employee.cen}/leave-balance?as_of=2026-03-31"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["employee_cen"], self.employee.cen)
        self.assertIn("CL", response.data["balances"])
        self.assertEqual(response.data["balances"]["CL"]["balance"], Decimal("12.00"))

    # 2. GET /api/employees/{cen}/leave-ledger
    def test_api_leave_ledger(self):
        url = f"/api/employees/{self.employee.cen}/leave-ledger"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["transaction_type"], "OPENING_BALANCE")

    # 3. POST /api/leave-applications
    def test_api_post_leave_application(self):
        payload = {
            "employee_cen": self.employee.cen,
            "leave_type_code": "CL",
            "from_date": "2026-08-01",
            "to_date": "2026-08-02",
            "days": 2,
            "reason": "Family function",
        }
        response = self.client.post("/api/leave-applications", payload, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["status"], "APPLIED")

    # 4. POST /api/leave-applications/{id}/recommend
    def test_api_recommend_leave(self):
        app = apply_leave(
            self.employee, self.cl_type,
            date(2026, 8, 1), date(2026, 8, 2), Decimal("2.00"), "Family function",
        )
        url = f"/api/leave-applications/{app.pk}/recommend"
        response = self.client.post(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "RECOMMENDED")

    # 5. POST /api/leave-applications/{id}/sanction
    def test_api_sanction_leave(self):
        app = apply_leave(
            self.employee, self.cl_type,
            date(2026, 8, 1), date(2026, 8, 2), Decimal("2.00"), "Family function",
        )
        recommend_leave(app, self.user)
        url = f"/api/leave-applications/{app.pk}/sanction"
        response = self.client.post(url, {"order_number": "ORD-API-01"}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "SANCTIONED")
        self.assertEqual(response.data["order_number"], "ORD-API-01")

    # 6. POST /api/leave-applications/{id}/cancel
    def test_api_cancel_leave(self):
        app = apply_leave(
            self.employee, self.cl_type,
            date(2026, 8, 1), date(2026, 8, 2), Decimal("2.00"), "Family function",
        )
        url = f"/api/leave-applications/{app.pk}/cancel"
        response = self.client.post(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "CANCELLED")

    # 7. GET /api/leave-applications?society=&status=&from=&to=
    def test_api_get_leave_applications_filtering(self):
        app = apply_leave(
            self.employee, self.cl_type,
            date(2026, 8, 1), date(2026, 8, 2), Decimal("2.00"), "Family function",
        )
        url = f"/api/leave-applications?society=API_SOC&status=APPLIED&from=2026-07-01&to=2026-08-31"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)

    # 8. POST /api/attendance/bulk
    def test_api_post_attendance_bulk(self):
        payload = {
            "society": "API_SOC",
            "attendance_date": "2026-11-10",
            "records": [
                {"employee_cen": self.employee.cen, "status": "PRESENT", "remarks": "API attendance"},
            ],
        }
        response = self.client.post("/api/attendance/bulk", payload, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(response.data), 1)

    # 9. GET /api/attendance?society=&month=
    def test_api_get_attendance(self):
        record_attendance(self.employee, date(2026, 11, 10), "PRESENT", recorded_by=self.user)
        url = f"/api/attendance?society=API_SOC&month=2026-11"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)

    # 10. POST /api/leave/year-end-processing
    def test_api_year_end_processing(self):
        response = self.client.post("/api/leave/year-end-processing", {"year": 2026}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["year"], 2026)
        self.assertIn("lapse_transactions_created", response.data)

    def test_api_unauthenticated_returns_401(self):
        unauth_client = APIClient()
        response = unauth_client.get(f"/api/employees/{self.employee.cen}/leave-balance")
        self.assertEqual(response.status_code, 401)
