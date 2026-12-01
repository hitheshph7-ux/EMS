
from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateRangeField, RangeOperators
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Func, Q, Value


class LeaveType(models.Model):
    class AccrualMethod(models.TextChoices):
        NONE = "NONE", "No automatic accrual"
        MONTHLY = "MONTHLY", "Monthly"
        QUARTERLY = "QUARTERLY", "Quarterly"
        YEARLY = "YEARLY", "Yearly"
        DUTY_PERIOD = "DUTY_PERIOD", "Period of duty"

    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=100)

    accrual_method = models.CharField(
        max_length=20,
        choices=AccrualMethod.choices,
        default=AccrualMethod.NONE,
    )
    accrual_rate = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0)],
    )
    maximum_accumulation = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )

    lapses_at_year_end = models.BooleanField(default=False)
    can_be_encashed = models.BooleanField(default=False)
    counts_toward_pension_service = models.BooleanField(default=False)

    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.code} - {self.name}"


class HolidayCalendar(models.Model):
    district = models.ForeignKey(
        "societies.District",
        on_delete=models.PROTECT,
        related_name="holidays",
    )
    name = models.CharField(max_length=150)
    holiday_date = models.DateField()
    description = models.TextField(blank=True)

    class Meta:
        ordering = ("holiday_date",)
        constraints = [
            models.UniqueConstraint(
                fields=("district", "holiday_date"),
                name="unique_district_holiday_date",
            )
        ]

    def __str__(self):
        return f"{self.name} - {self.holiday_date}"


class LeaveTransaction(models.Model):
    class TransactionType(models.TextChoices):
        CREDIT = "CREDIT", "Credit"
        DEBIT = "DEBIT", "Debit"
        LAPSE = "LAPSE", "Lapse"
        ENCASHMENT = "ENCASHMENT", "Encashment"
        OPENING_BALANCE = "OPENING_BALANCE", "Opening Balance"

    employee = models.ForeignKey(
        "EMS.Employee",
        on_delete=models.PROTECT,
        related_name="leave_transactions",
    )
    leave_type = models.ForeignKey(
        LeaveType,
        on_delete=models.PROTECT,
        related_name="transactions",
    )
    transaction_type = models.CharField(
        max_length=20,
        choices=TransactionType.choices,
    )
    days = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        validators=[MinValueValidator(0)],
    )
    effective_date = models.DateField()
    reference = models.CharField(max_length=150, blank=True)
    remarks = models.TextField(blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="leave_transactions_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("effective_date", "id")
        indexes = [
            models.Index(fields=("employee", "leave_type", "effective_date")),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(days__gt=0),
                name="leave_transaction_days_positive",
            )
        ]

    def __str__(self):
        return (
            f"{self.employee.cen} - {self.leave_type.code} "
            f"- {self.transaction_type} - {self.days}"
        )


class LeaveBalanceSnapshot(models.Model):
    employee = models.ForeignKey(
        "EMS.Employee",
        on_delete=models.CASCADE,
        related_name="leave_balance_snapshots",
    )
    leave_type = models.ForeignKey(
        LeaveType,
        on_delete=models.PROTECT,
        related_name="balance_snapshots",
    )
    balance = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        default=0,
    )
    as_of_date = models.DateField()
    rebuilt_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("employee", "leave_type"),
                name="unique_employee_leave_balance",
            )
        ]

    def __str__(self):
        return f"{self.employee.cen} - {self.leave_type.code}: {self.balance}"


class LeaveApplication(models.Model):
    class Status(models.TextChoices):
        APPLIED = "APPLIED", "Applied"
        RECOMMENDED = "RECOMMENDED", "Recommended"
        SANCTIONED = "SANCTIONED", "Sanctioned"
        REJECTED = "REJECTED", "Rejected"
        CANCELLED = "CANCELLED", "Cancelled"

    class HalfDaySession(models.TextChoices):
        FIRST_HALF = "FIRST_HALF", "First Half"
        SECOND_HALF = "SECOND_HALF", "Second Half"

    employee = models.ForeignKey(
        "EMS.Employee",
        on_delete=models.PROTECT,
        related_name="leave_applications",
    )
    leave_type = models.ForeignKey(
        LeaveType,
        on_delete=models.PROTECT,
        related_name="applications",
    )

    from_date = models.DateField()
    to_date = models.DateField()
    days = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        validators=[MinValueValidator(0)],
    )

    is_half_day = models.BooleanField(default=False)
    half_day_session = models.CharField(
        max_length=15,
        choices=HalfDaySession.choices,
        blank=True,
    )

    reason = models.TextField()
    status = models.CharField(
        max_length=15,
        choices=Status.choices,
        default=Status.APPLIED,
    )

    recommended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="leave_applications_recommended",
    )
    sanctioned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="leave_applications_sanctioned",
    )
    sanctioning_authority = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="leave_applications_authorized",
    )

    order_number = models.CharField(max_length=100, blank=True)
    applied_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-applied_at",)
        indexes = [
            models.Index(fields=("employee", "status")),
            models.Index(fields=("from_date", "to_date")),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(to_date__gte=F("from_date")),
                name="leave_application_valid_date_range",
            ),
            models.CheckConstraint(
                condition=Q(days__gt=0),
                name="leave_application_days_positive",
            ),
            ExclusionConstraint(
                name="prevent_overlapping_sanctioned_leave",
                expressions=[
                    (F("employee"), RangeOperators.EQUAL),
                    (
                        Func(
                            F("from_date"),
                            F("to_date"),
                            Value("[]"),
                            function="DATERANGE",
                            output_field=DateRangeField(),
                        ),
                        RangeOperators.OVERLAPS,
                    ),
                ],
                condition=Q(status="SANCTIONED"),
            ),
        ]

    def __str__(self):
        return (
            f"{self.employee.cen} - {self.leave_type.code} "
            f"({self.from_date} to {self.to_date})"
        )


class AttendanceRecord(models.Model):
    class AttendanceStatus(models.TextChoices):
        PRESENT = "PRESENT", "Present"
        ABSENT = "ABSENT", "Absent"
        ON_LEAVE = "ON_LEAVE", "On Leave"
        HOLIDAY = "HOLIDAY", "Holiday"
        HALF_DAY = "HALF_DAY", "Half Day"

    class Source(models.TextChoices):
        MANUAL = "MANUAL", "Manual Entry"
        BIOMETRIC = "BIOMETRIC", "Biometric Device"

    employee = models.ForeignKey(
        "EMS.Employee",
        on_delete=models.PROTECT,
        related_name="attendance_records",
    )
    attendance_date = models.DateField()
    status = models.CharField(
        max_length=15,
        choices=AttendanceStatus.choices,
    )
    source = models.CharField(
        max_length=15,
        choices=Source.choices,
        default=Source.MANUAL,
    )
    source_reference = models.CharField(max_length=150, blank=True)
    remarks = models.TextField(blank=True)

    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_records_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-attendance_date",)
        constraints = [
            models.UniqueConstraint(
                fields=("employee", "attendance_date"),
                name="unique_employee_attendance_date",
            )
        ]

    def __str__(self):
        return f"{self.employee.cen} - {self.attendance_date} - {self.status}"
