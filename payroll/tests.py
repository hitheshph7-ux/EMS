
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase

from rest_framework.test import APIClient

from EMS.models import Employee, CENCounter
from payroll.models import (
    PayComponent,
    PayComponentRate,
    PayrollRun,
    Payslip,
    PayslipLine,
    ArrearItem,
)
from payroll.services import (
    generate_payroll,
    PayrollGenerationError,
)


class PayrollModelTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        CENCounter.objects.get_or_create(
            pk=1,
            defaults={"next_number": 1},
        )

        cls.employee = Employee.objects.create(
            full_name="Test Employee",
            date_of_birth=date(1995, 5, 10),
            gender="MALE",
            mobile="9000000001",
            society="Test Society",
        )

        cls.component = PayComponent.objects.create(
            code="BASIC_TEST",
            name="Basic Pay Test",
            component_type="EARNING",
            calculation_method="FIXED",
        )

        cls.payroll_run = PayrollRun.objects.create(
            society="Test Society",
            month=11,
            year=2026,
        )

        cls.payslip = Payslip.objects.create(
            payroll_run=cls.payroll_run,
            employee=cls.employee,
            gross=Decimal("30000.00"),
            deductions=Decimal("5000.00"),
            net=Decimal("25000.00"),
        )

    def test_pay_component_creation(self):
        self.assertEqual(self.component.code, "BASIC_TEST")
        self.assertEqual(self.component.component_type, "EARNING")
        self.assertTrue(self.component.is_active)

    def test_pay_component_rate_creation(self):
        rate = PayComponentRate.objects.create(
            component=self.component,
            effective_from=date(2026, 1, 1),
            effective_to=None,
            value=Decimal("30000.00"),
        )

        self.assertEqual(rate.component, self.component)
        self.assertEqual(rate.value, Decimal("30000.00"))

    def test_payroll_run_creation(self):
        self.assertEqual(self.payroll_run.status, "DRAFT")
        self.assertEqual(self.payroll_run.month, 11)
        self.assertEqual(self.payroll_run.year, 2026)

    def test_payslip_creation(self):
        self.assertEqual(self.payslip.employee, self.employee)
        self.assertEqual(self.payslip.gross, Decimal("30000.00"))
        self.assertEqual(self.payslip.deductions, Decimal("5000.00"))
        self.assertEqual(self.payslip.net, Decimal("25000.00"))

    def test_payslip_line_creation(self):
        line = PayslipLine.objects.create(
            payslip=self.payslip,
            component=self.component,
            amount=Decimal("30000.00"),
            calculation_basis={"method": "FIXED"},
        )

        self.assertEqual(line.amount, Decimal("30000.00"))
        self.assertEqual(line.payslip, self.payslip)
        self.assertEqual(line.component, self.component)

    def test_arrear_item_creation_and_balance(self):
        arrear = ArrearItem.objects.create(
            employee=self.employee,
            component=self.component,
            period_month=10,
            period_year=2026,
            amount=Decimal("10000.00"),
            paid_amount=Decimal("4000.00"),
            status=ArrearItem.Status.PARTIALLY_PAID,
        )

        self.assertEqual(
            arrear.status,
            ArrearItem.Status.PARTIALLY_PAID,
        )
        self.assertEqual(
            arrear.balance,
            Decimal("6000.00"),
        )

    def test_duplicate_payroll_run_is_not_allowed(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PayrollRun.objects.create(
                    society="Test Society",
                    month=11,
                    year=2026,
                )

    def test_duplicate_employee_payslip_is_not_allowed(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Payslip.objects.create(
                    payroll_run=self.payroll_run,
                    employee=self.employee,
                )


class PayrollGenerationTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        CENCounter.objects.get_or_create(
            pk=1,
            defaults={"next_number": 1},
        )

        cls.employee = Employee.objects.create(
            full_name="Active Test Employee",
            date_of_birth=date(1995, 5, 10),
            gender="MALE",
            mobile="9000000002",
            society="Generation Society",
            status=Employee.EmployeeStatus.ACTIVE,
        )

        cls.component = PayComponent.objects.create(
            code="GEN_BASIC",
            name="Generation Basic",
            component_type="EARNING",
            calculation_method="FIXED",
        )

        PayComponentRate.objects.create(
            component=cls.component,
            effective_from=date(2026, 1, 1),
            effective_to=None,
            value=Decimal("30000.00"),
        )

    def setUp(self):
        self.payroll_run = PayrollRun.objects.create(
            society="Generation Society",
            month=11,
            year=2026,
        )

    def test_successful_payroll_generation(self):
        result = generate_payroll(
            payroll_run=self.payroll_run,
            user=None,
        )

        self.payroll_run.refresh_from_db()

        payslip = Payslip.objects.get(
            payroll_run=self.payroll_run,
            employee=self.employee,
        )

        self.assertEqual(self.payroll_run.status, "GENERATED")
        self.assertEqual(result["employees_processed"], 1)
        self.assertEqual(result["payslips_created"], 1)
        self.assertEqual(payslip.gross, Decimal("30000.00"))
        self.assertEqual(payslip.deductions, Decimal("0.00"))
        self.assertEqual(payslip.net, Decimal("30000.00"))
        self.assertEqual(payslip.lines.count(), 1)

    def test_generation_fails_without_active_employees(self):
        self.employee.status = Employee.EmployeeStatus.DRAFT
        self.employee.save()

        with self.assertRaisesMessage(
            PayrollGenerationError,
            "No ACTIVE employees found",
        ):
            generate_payroll(
                payroll_run=self.payroll_run,
                user=None,
            )

        self.payroll_run.refresh_from_db()

        self.assertEqual(self.payroll_run.status, "DRAFT")
        self.assertEqual(
            Payslip.objects.filter(
                payroll_run=self.payroll_run
            ).count(),
            0,
        )

    def test_generation_fails_for_unsupported_calculation(self):
        self.component.calculation_method = "FORMULA"
        self.component.save(update_fields=["calculation_method"])

        with self.assertRaisesMessage(
            PayrollGenerationError,
            "Only FIXED calculation is currently supported",
        ):
            generate_payroll(
                payroll_run=self.payroll_run,
                user=None,
            )

        self.payroll_run.refresh_from_db()

        self.assertEqual(self.payroll_run.status, "DRAFT")
        self.assertEqual(
            Payslip.objects.filter(
                payroll_run=self.payroll_run
            ).count(),
            0,
        )


class ArrearPaymentAPITests(TestCase):

    @classmethod
    def setUpTestData(cls):
        CENCounter.objects.get_or_create(
            pk=1,
            defaults={"next_number": 1},
        )

        cls.employee = Employee.objects.create(
            full_name="Arrear Payment Test Employee",
            date_of_birth=date(1995, 5, 10),
            gender="MALE",
            mobile="9000000003",
            society="Arrear Test Society",
        )

        cls.component = PayComponent.objects.create(
            code="ARREAR_TEST",
            name="Arrear Test Component",
            component_type="EARNING",
            calculation_method="FIXED",
        )

    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            username="payroll_test_user",
            password="TestPassword123!",
        )

        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

        self.arrear = ArrearItem.objects.create(
            employee=self.employee,
            component=self.component,
            period_month=11,
            period_year=2026,
            amount=Decimal("5000.00"),
        )

    def payment_url(self, arrear_id):
        return f"/api/payroll/arrears/{arrear_id}/record-payment/"

    def test_partial_payment_updates_balance_and_status(self):
        response = self.client.post(
            self.payment_url(self.arrear.pk),
            {"amount": "2000.00"},
            format="json",
        )

        self.assertEqual(response.status_code, 200)

        self.arrear.refresh_from_db()

        self.assertEqual(self.arrear.paid_amount, Decimal("2000.00"))
        self.assertEqual(self.arrear.balance, Decimal("3000.00"))
        self.assertEqual(
            self.arrear.status,
            ArrearItem.Status.PARTIALLY_PAID,
        )

    def test_full_payment_changes_status_to_paid(self):
        response = self.client.post(
            self.payment_url(self.arrear.pk),
            {"amount": "5000.00"},
            format="json",
        )

        self.assertEqual(response.status_code, 200)

        self.arrear.refresh_from_db()

        self.assertEqual(self.arrear.paid_amount, Decimal("5000.00"))
        self.assertEqual(self.arrear.balance, Decimal("0.00"))
        self.assertEqual(
            self.arrear.status,
            ArrearItem.Status.PAID,
        )

    def test_overpayment_is_rejected(self):
        response = self.client.post(
            self.payment_url(self.arrear.pk),
            {"amount": "6000.00"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)

        self.arrear.refresh_from_db()

        self.assertEqual(self.arrear.paid_amount, Decimal("0.00"))
        self.assertEqual(self.arrear.balance, Decimal("5000.00"))
        self.assertEqual(
            self.arrear.status,
            ArrearItem.Status.PENDING,
        )

    def test_zero_payment_is_rejected(self):
        response = self.client.post(
            self.payment_url(self.arrear.pk),
            {"amount": "0.00"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)

        self.arrear.refresh_from_db()

        self.assertEqual(self.arrear.paid_amount, Decimal("0.00"))

    def test_payment_on_already_paid_arrear_is_rejected(self):
        self.arrear.paid_amount = self.arrear.amount
        self.arrear.status = ArrearItem.Status.PAID
        self.arrear.save()

        response = self.client.post(
            self.payment_url(self.arrear.pk),
            {"amount": "100.00"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)

        self.arrear.refresh_from_db()

        self.assertEqual(self.arrear.paid_amount, Decimal("5000.00"))
        self.assertEqual(
            self.arrear.status,
            ArrearItem.Status.PAID,
        )

    def test_payment_on_cancelled_arrear_is_rejected(self):
        self.arrear.status = ArrearItem.Status.CANCELLED
        self.arrear.save(update_fields=["status"])

        response = self.client.post(
            self.payment_url(self.arrear.pk),
            {"amount": "100.00"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)

        self.arrear.refresh_from_db()

        self.assertEqual(self.arrear.paid_amount, Decimal("0.00"))
        self.assertEqual(
            self.arrear.status,
            ArrearItem.Status.CANCELLED,
        )

    def test_payment_for_nonexistent_arrear_returns_404(self):
        response = self.client.post(
            self.payment_url(99999),
            {"amount": "100.00"},
            format="json",
        )

        self.assertEqual(response.status_code, 404)

    def test_paid_arrear_amount_cannot_be_changed(self):
        self.arrear.paid_amount = self.arrear.amount
        self.arrear.status = ArrearItem.Status.PAID
        self.arrear.save()

        response = self.client.patch(
            f"/api/payroll/arrears/{self.arrear.pk}/",
            {"amount": "6000.00"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)

        self.arrear.refresh_from_db()

        self.assertEqual(
            self.arrear.amount,
            Decimal("5000.00"),
        )
        self.assertEqual(
            self.arrear.paid_amount,
            Decimal("5000.00"),
        )


class PayrollRunProtectionAPITests(TestCase):

    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            username="payroll_run_test_user",
            password="TestPassword123!",
        )

        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

        self.payroll_run = PayrollRun.objects.create(
            society="Protection Test Society",
            month=11,
            year=2026,
            status=PayrollRun.Status.PAID,
        )

    def test_paid_payroll_run_cannot_be_edited(self):
        response = self.client.patch(
            f"/api/payroll/runs/{self.payroll_run.pk}/",
            {"month": 10},
            format="json",
        )

        self.assertEqual(response.status_code, 400)

        self.payroll_run.refresh_from_db()

        self.assertEqual(self.payroll_run.month, 11)
        self.assertEqual(
            self.payroll_run.status,
            PayrollRun.Status.PAID,
        )
