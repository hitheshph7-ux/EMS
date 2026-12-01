
from django.db import models
from django.conf import settings
from django.core.validators import MinValueValidator, MaxValueValidator


class PayComponent(models.Model):

    class ComponentType(models.TextChoices):
        EARNING = "EARNING", "Earning"
        DEDUCTION = "DEDUCTION", "Deduction"

    class CalculationMethod(models.TextChoices):
        FIXED = "FIXED", "Fixed Amount"
        PERCENTAGE_OF = "PERCENTAGE_OF", "Percentage Of"
        SLAB = "SLAB", "Slab Based"
        FORMULA = "FORMULA", "Formula"
        EXTERNAL = "EXTERNAL", "External Calculation"

    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=150)

    component_type = models.CharField(
        max_length=20,
        choices=ComponentType.choices,
    )

    calculation_method = models.CharField(
        max_length=20,
        choices=CalculationMethod.choices,
    )

    sequence = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("sequence", "name")

    def __str__(self):
        return f"{self.code} - {self.name}"


class PayComponentRate(models.Model):

    component = models.ForeignKey(
        PayComponent,
        on_delete=models.PROTECT,
        related_name="rates",
    )

    effective_from = models.DateField()
    effective_to = models.DateField(
        null=True,
        blank=True,
    )

    value = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(0)],
    )

    # Temporary references until Module 3 models are available.
    applicable_scale = models.CharField(
        max_length=100,
        blank=True,
    )

    applicable_designation = models.CharField(
        max_length=150,
        blank=True,
    )

    order_reference = models.CharField(
        max_length=150,
        blank=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("component", "-effective_from")
        indexes = [
            models.Index(
                fields=[
                    "component",
                    "effective_from",
                    "effective_to",
                ]
            )
        ]

    def __str__(self):
        return f"{self.component.code} - {self.value}"


class PayrollRun(models.Model):

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        GENERATED = "GENERATED", "Generated"
        APPROVED = "APPROVED", "Approved"
        PAID = "PAID", "Paid"
        CLOSED = "CLOSED", "Closed"

    society = models.CharField(max_length=150)
    month = models.PositiveSmallIntegerField()
    year = models.PositiveSmallIntegerField()

    status = models.CharField(
        max_length=15,
        choices=Status.choices,
        default=Status.DRAFT,
    )

    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="generated_payroll_runs",
    )

    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_payroll_runs",
    )

    locked_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    # Payment tracking
    paid_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="paid_payroll_runs",
    )

    paid_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-year", "-month")
        constraints = [
            models.UniqueConstraint(
                fields=["society", "month", "year"],
                name="unique_society_monthly_payroll",
            )
        ]

    def __str__(self):
        return f"{self.society} - {self.month}/{self.year}"


class Payslip(models.Model):

    payroll_run = models.ForeignKey(
        PayrollRun,
        on_delete=models.PROTECT,
        related_name="payslips",
    )

    employee = models.ForeignKey(
        "EMS.Employee",
        on_delete=models.PROTECT,
        related_name="payslips",
    )

    snapshot = models.JSONField(
        default=dict,
        blank=True,
    )

    gross = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
    )

    deductions = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
    )

    net = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("employee__full_name",)
        constraints = [
            models.UniqueConstraint(
                fields=["payroll_run", "employee"],
                name="unique_employee_payslip_per_run",
            )
        ]

    def __str__(self):
        return (
            f"{self.employee.full_name} - "
            f"{self.payroll_run.month}/{self.payroll_run.year}"
        )


class PayslipLine(models.Model):

    payslip = models.ForeignKey(
        Payslip,
        on_delete=models.CASCADE,
        related_name="lines",
    )

    component = models.ForeignKey(
        PayComponent,
        on_delete=models.PROTECT,
        related_name="payslip_lines",
    )

    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(0)],
    )

    calculation_basis = models.JSONField(
        default=dict,
        blank=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("component__sequence", "component__name")

    def __str__(self):
        return (
            f"{self.payslip.employee.full_name} - "
            f"{self.component.name} - {self.amount}"
        )


class ArrearItem(models.Model):

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PARTIALLY_PAID = "PARTIALLY_PAID", "Partially Paid"
        PAID = "PAID", "Paid"
        CANCELLED = "CANCELLED", "Cancelled"

    employee = models.ForeignKey(
        "EMS.Employee",
        on_delete=models.PROTECT,
        related_name="arrear_items",
    )

    component = models.ForeignKey(
        PayComponent,
        on_delete=models.PROTECT,
        related_name="arrear_items",
    )

    # Month and year for which the arrear is due.
    period_month = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(12)],
    )

    period_year = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(2000)],
    )

    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(0)],
    )

    paid_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0)],
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )

    reference = models.CharField(
        max_length=150,
        blank=True,
    )

    notes = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-period_year", "-period_month")

    def __str__(self):
        return (
            f"{self.employee.full_name} - "
            f"{self.component.name} - "
            f"{self.period_month}/{self.period_year}"
        )

    @property
    def balance(self):
        return self.amount - self.paid_amount

