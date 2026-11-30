from decimal import Decimal, ROUND_HALF_UP
from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from EMS.models import ServiceEvent, RecruitmentRecord
from EMS.services import submit_event, approve_event
from societies.models import Society

from .models import (
    LeaveType,
    LeaveTransaction,
    LeaveBalanceSnapshot,
    LeaveApplication,
    HolidayCalendar,
    AttendanceRecord,
)


# =========================================================
# 1. LEAVE BALANCE & SNAPSHOTS
# =========================================================

def calculate_leave_balance(employee, leave_type, as_of_date=None):
    """
    Calculate leave balance for an employee from transaction history.
    Transactions are always the single source of truth.
    """
    if as_of_date is None:
        as_of_date = timezone.localdate()

    transactions = LeaveTransaction.objects.filter(
        employee=employee,
        leave_type=leave_type,
        effective_date__lte=as_of_date,
    )

    balance = Decimal("0.00")

    for item in transactions:
        if item.transaction_type in ("CREDIT", "OPENING_BALANCE"):
            balance += item.days
        elif item.transaction_type in ("DEBIT", "LAPSE", "ENCASHMENT"):
            balance -= item.days

    return balance


def get_employee_leave_balances(employee, as_of_date=None):
    """
    Return dictionary of balances for all active leave types.
    """
    balances = {}

    for leave_type in LeaveType.objects.filter(is_active=True):
        balances[leave_type.code] = {
            "leave_type": leave_type.name,
            "balance": calculate_leave_balance(
                employee,
                leave_type,
                as_of_date,
            ),
        }

    return balances


def rebuild_leave_balance_snapshot(employee, as_of_date=None):
    """
    Rebuild leave balance snapshots for an employee from transaction history.
    The snapshot is a read cache and never the source of truth.
    """
    if as_of_date is None:
        as_of_date = timezone.localdate()

    snapshots = []
    for leave_type in LeaveType.objects.filter(is_active=True):
        balance = calculate_leave_balance(employee, leave_type, as_of_date)
        snapshot, _ = LeaveBalanceSnapshot.objects.update_or_create(
            employee=employee,
            leave_type=leave_type,
            defaults={
                "balance": balance,
                "as_of_date": as_of_date,
            },
        )
        snapshots.append(snapshot)

    return snapshots


# =========================================================
# 2. LEAVE LEDGER TRANSACTION
# =========================================================

@transaction.atomic
def add_leave_transaction(
    employee,
    leave_type,
    transaction_type,
    days,
    effective_date,
    reference="",
    remarks="",
    created_by=None,
):
    days = Decimal(str(days))

    if days <= 0:
        raise ValidationError("Leave days must be greater than zero.")

    valid_types = (
        "CREDIT",
        "DEBIT",
        "LAPSE",
        "ENCASHMENT",
        "OPENING_BALANCE",
    )

    if transaction_type not in valid_types:
        raise ValidationError("Invalid leave transaction type.")

    employee = employee.__class__.objects.select_for_update().get(
        pk=employee.pk
    )

    if transaction_type in ("DEBIT", "LAPSE", "ENCASHMENT"):
        if leave_type.code != "LWA":
            balance = calculate_leave_balance(
                employee,
                leave_type,
                effective_date,
            )

            if days > balance:
                raise ValidationError(
                    f"Insufficient leave balance. Available: {balance}"
                )

    tx = LeaveTransaction.objects.create(
        employee=employee,
        leave_type=leave_type,
        transaction_type=transaction_type,
        days=days,
        effective_date=effective_date,
        reference=reference,
        remarks=remarks,
        created_by=created_by,
    )

    return tx


# =========================================================
# 3. EMPLOYEE ELIGIBILITY & JOINING / RETIREMENT VALIDATION
# =========================================================

def get_employee_joining_date(employee):
    """
    Retrieve employee's joining date from Service Book appointment event
    or recruitment records.
    """
    appointment = ServiceEvent.objects.filter(
        employee_cen=employee.cen,
        event_type="APPOINTMENT",
        status="APPROVED",
    ).order_by("effective_date").first()

    if appointment:
        return appointment.effective_date

    recruitment = RecruitmentRecord.objects.filter(
        employee_cen=employee.cen
    ).order_by("recruitment_date").first()

    if recruitment:
        return recruitment.recruitment_date

    return None


def validate_employee_leave_eligibility(employee, from_date, to_date):
    """
    Validate that leave dates do not precede employee's joining date
    and do not occur after retirement.
    """
    joining_date = get_employee_joining_date(employee)
    if joining_date and from_date < joining_date:
        raise ValidationError(
            f"Leave cannot be sanctioned before the employee's joining date ({joining_date})."
        )

    if employee.status == "RETIRED":
        raise ValidationError(
            "Leave cannot be sanctioned after the employee's retirement."
        )


# =========================================================
# 4. APPLY FOR LEAVE
# =========================================================

@transaction.atomic
def apply_leave(
    employee,
    leave_type,
    from_date,
    to_date,
    days,
    reason,
    is_half_day=False,
    half_day_session=None,
):
    days = Decimal(str(days))

    if from_date > to_date:
        raise ValidationError("Invalid leave date range.")

    if days <= 0:
        raise ValidationError("Leave days must be greater than zero.")

    if is_half_day and days != Decimal("0.50"):
        raise ValidationError("Half-day leave must be 0.50 days.")

    if is_half_day and half_day_session not in (
        "FIRST_HALF",
        "SECOND_HALF",
    ):
        raise ValidationError(
            "Select FIRST_HALF or SECOND_HALF for half-day leave."
        )

    # Commuted leave requires medical grounds
    if leave_type.code == "COMMUTED" and not (reason and str(reason).strip()):
        raise ValidationError(
            "Medical grounds/reason are required for commuted leave."
        )

    validate_employee_leave_eligibility(employee, from_date, to_date)

    return LeaveApplication.objects.create(
        employee=employee,
        leave_type=leave_type,
        from_date=from_date,
        to_date=to_date,
        days=days,
        reason=reason,
        is_half_day=is_half_day,
        half_day_session=half_day_session or "",
        status="APPLIED",
    )


# =========================================================
# 5. RECOMMEND LEAVE
# =========================================================

@transaction.atomic
def recommend_leave(application, recommended_by):
    application = LeaveApplication.objects.select_for_update().get(
        pk=application.pk
    )

    if application.status != "APPLIED":
        raise ValidationError("Only applied leave can be recommended.")

    application.status = "RECOMMENDED"
    application.recommended_by = recommended_by

    application.save(
        update_fields=[
            "status",
            "recommended_by",
            "updated_at",
        ]
    )

    return application


# =========================================================
# 6. LWA SERVICE BOOK INTEGRATION (MODULE 3)
# =========================================================

@transaction.atomic
def create_lwa_service_event(application, actor=None):
    """
    Creates and approves a ServiceEvent in Module 3 for Leave Without Allowance (LWA).
    Prevents duplicate events and rolls back enclosing transaction on failure.
    """
    if application.leave_type.code != "LWA":
        return None

    employee = application.employee

    if not employee.cen:
        raise ValidationError(
            "Employee must have a CEN before creating a Service Book event."
        )

    # Prevent duplicate events for the same employee and leave dates
    existing = ServiceEvent.objects.filter(
        employee_cen=employee.cen,
        event_type="LEAVE",
        status__in=["DRAFT", "SUBMITTED", "APPROVED"],
        effective_date=application.from_date,
        payload__end_date=application.to_date.isoformat(),
    ).first()

    if existing:
        raise ValidationError(
            "A Service Book leave event already exists for these dates."
        )

    event = ServiceEvent.objects.create(
        employee_cen=employee.cen,
        event_type="LEAVE",
        effective_date=application.from_date,
        payload={
            "start_date": application.from_date.isoformat(),
            "end_date": application.to_date.isoformat(),
            "leave_type": "LWA",
            "leave_application_id": application.pk,
        },
        created_by=actor,
    )

    submit_event(event, actor=actor)
    approve_event(event, actor=actor)

    return event


# =========================================================
# 7. SANCTION LEAVE
# =========================================================

@transaction.atomic
def sanction_leave(
    application,
    sanctioned_by,
    sanctioning_authority=None,
    order_number="",
):
    application = LeaveApplication.objects.select_for_update().get(
        pk=application.pk
    )

    if application.status != "RECOMMENDED":
        raise ValidationError("Only recommended leave can be sanctioned.")

    validate_employee_leave_eligibility(
        application.employee,
        application.from_date,
        application.to_date,
    )

    overlapping = LeaveApplication.objects.filter(
        employee=application.employee,
        status="SANCTIONED",
        from_date__lte=application.to_date,
        to_date__gte=application.from_date,
    ).exclude(pk=application.pk).exists()

    if overlapping:
        raise ValidationError(
            "The employee already has sanctioned leave during these dates."
        )

    add_leave_transaction(
        employee=application.employee,
        leave_type=application.leave_type,
        transaction_type="DEBIT",
        days=application.days,
        effective_date=application.from_date,
        reference=f"Leave Application {application.pk}",
        remarks="Leave sanctioned",
        created_by=sanctioned_by,
    )

    # Create a Service Book event for Leave Without Allowance (Module 3).
    # If integration fails, atomic rollback ensures no orphan debit or partial sanction.
    create_lwa_service_event(
        application,
        actor=sanctioned_by,
    )

    from django.contrib.auth import get_user_model
    User = get_user_model()
    if isinstance(sanctioning_authority, (int, str)) and sanctioning_authority:
        try:
            sanctioning_authority = User.objects.get(pk=int(sanctioning_authority))
        except (User.DoesNotExist, ValueError):
            sanctioning_authority = None
    elif not isinstance(sanctioning_authority, User):
        sanctioning_authority = None

    application.status = "SANCTIONED"
    application.sanctioned_by = sanctioned_by
    application.sanctioning_authority = sanctioning_authority
    application.order_number = order_number

    application.save(
        update_fields=[
            "status",
            "sanctioned_by",
            "sanctioning_authority",
            "order_number",
            "updated_at",
        ]
    )

    rebuild_leave_balance_snapshot(application.employee, application.from_date)

    return application


# =========================================================
# 8. REJECT LEAVE
# =========================================================

@transaction.atomic
def reject_leave(application):
    application = LeaveApplication.objects.select_for_update().get(
        pk=application.pk
    )

    if application.status not in ("APPLIED", "RECOMMENDED"):
        raise ValidationError(
            "This leave application cannot be rejected."
        )

    application.status = "REJECTED"

    application.save(
        update_fields=[
            "status",
            "updated_at",
        ]
    )

    return application


# =========================================================
# 9. CANCEL LEAVE APPLICATION
# =========================================================

@transaction.atomic
def cancel_leave(application, cancelled_by=None):
    application = LeaveApplication.objects.select_for_update().get(
        pk=application.pk
    )

    if application.status not in ("APPLIED", "RECOMMENDED", "SANCTIONED"):
        raise ValidationError(
            "Only applied, recommended, or sanctioned leave can be cancelled."
        )

    previous_status = application.status
    application.status = "CANCELLED"

    application.save(
        update_fields=[
            "status",
            "updated_at",
        ]
    )

    # If the leave was previously sanctioned, refund the debited days
    if previous_status == "SANCTIONED":
        add_leave_transaction(
            employee=application.employee,
            leave_type=application.leave_type,
            transaction_type="CREDIT",
            days=application.days,
            effective_date=timezone.localdate(),
            reference=f"Leave Application {application.pk} Cancellation",
            remarks="Refund of cancelled sanctioned leave",
            created_by=cancelled_by,
        )
        rebuild_leave_balance_snapshot(application.employee)

    return application


# =========================================================
# 10. HOLIDAY CALENDAR & HOLIDAY HANDLING
# =========================================================

def get_district_holidays(district, year):
    return HolidayCalendar.objects.filter(
        district=district,
        holiday_date__year=year,
    ).order_by("holiday_date")


def is_district_holiday(district, attendance_date):
    if not district:
        return False
    return HolidayCalendar.objects.filter(
        district=district,
        holiday_date=attendance_date,
    ).exists()


def get_employee_district(employee):
    if not employee or not employee.society:
        return None
    society = Society.objects.filter(
        Q(name=employee.society) | Q(registration_number=employee.society)
    ).first()
    return society.district if society else None


def get_prefix_holidays(district, from_date):
    """
    Return consecutive public holidays immediately preceding from_date.
    """
    if not district:
        return []
    holidays = []
    current_check = from_date - timedelta(days=1)
    while is_district_holiday(district, current_check):
        holidays.append(current_check)
        current_check -= timedelta(days=1)
    holidays.reverse()
    return holidays


def get_suffix_holidays(district, to_date):
    """
    Return consecutive public holidays immediately following to_date.
    """
    if not district:
        return []
    holidays = []
    current_check = to_date + timedelta(days=1)
    while is_district_holiday(district, current_check):
        holidays.append(current_check)
        current_check += timedelta(days=1)
    return holidays


def get_leave_period_holidays(district, from_date, to_date):
    """
    Return all public holidays falling within the leave period [from_date, to_date].
    """
    if not district:
        return HolidayCalendar.objects.none()
    return HolidayCalendar.objects.filter(
        district=district,
        holiday_date__gte=from_date,
        holiday_date__lte=to_date,
    ).order_by("holiday_date")


# =========================================================
# 11. ATTENDANCE RECORDING
# =========================================================

@transaction.atomic
def record_attendance(
    employee,
    attendance_date,
    status,
    source="MANUAL",
    source_reference="",
    remarks="",
    recorded_by=None,
):
    valid_statuses = (
        "PRESENT",
        "ABSENT",
        "ON_LEAVE",
        "HOLIDAY",
        "HALF_DAY",
    )

    if status not in valid_statuses:
        raise ValidationError("Invalid attendance status.")

    if source not in ("MANUAL", "BIOMETRIC"):
        raise ValidationError("Invalid attendance source.")

    record, created = AttendanceRecord.objects.update_or_create(
        employee=employee,
        attendance_date=attendance_date,
        defaults={
            "status": status,
            "source": source,
            "source_reference": source_reference,
            "remarks": remarks,
            "recorded_by": recorded_by,
        },
    )

    return record


# =========================================================
# 12. YEAR-END LEAVE LAPSE
# =========================================================

@transaction.atomic
def process_year_end_lapse(employee, year, created_by=None):
    year_end_date = date(year, 12, 31)

    processed = []

    leave_types = LeaveType.objects.filter(
        is_active=True,
        lapses_at_year_end=True,
    )

    for leave_type in leave_types:
        reference = (
            f"YEAR_END_LAPSE_{year}_{employee.pk}_{leave_type.pk}"
        )

        already_processed = LeaveTransaction.objects.filter(
            employee=employee,
            leave_type=leave_type,
            transaction_type="LAPSE",
            reference=reference,
        ).exists()

        if already_processed:
            continue

        balance = calculate_leave_balance(
            employee,
            leave_type,
            year_end_date,
        )

        if balance > 0:
            lapse = LeaveTransaction.objects.create(
                employee=employee,
                leave_type=leave_type,
                transaction_type="LAPSE",
                days=balance,
                effective_date=year_end_date,
                reference=reference,
                remarks=f"Year-end leave lapse for {year}",
                created_by=created_by,
            )

            processed.append(lapse)

    return processed


# =========================================================
# 13. LEAVE ACCRUAL PROCESSING (EL & HPL)
# =========================================================

@transaction.atomic
def process_leave_accrual(
    employee,
    leave_type,
    period_start,
    period_end,
    created_by=None,
):
    """
    Process one configured leave-accrual period.
    - EL: Earned Leave is credited per period of duty, reduced proportionally for sanctioned LWA.
    - HPL: Half Pay Leave is credited separately based on configured rate.
    - Idempotent: duplicate credits for the same employee, leave type, and period are prevented.
    """
    if period_start > period_end:
        raise ValidationError("Invalid accrual period.")

    if not leave_type.is_active:
        raise ValidationError("Leave type is inactive.")

    if leave_type.code not in ("EL", "HPL"):
        raise ValidationError(
            f"Accrual processing is supported for EL and HPL, not {leave_type.code}."
        )

    if leave_type.accrual_method == "NONE":
        raise ValidationError(
            "No accrual method is configured for this leave type."
        )

    employee = employee.__class__.objects.select_for_update().get(
        pk=employee.pk
    )

    if employee.status != "ACTIVE":
        raise ValidationError(
            "Only active employees can receive leave accrual."
        )

    reference = (
        f"LEAVE_ACCRUAL_{employee.pk}_{leave_type.pk}_"
        f"{period_start.isoformat()}_{period_end.isoformat()}"
    )

    # Prevent duplicate credits for the same employee, leave type, and period.
    if LeaveTransaction.objects.filter(
        employee=employee,
        leave_type=leave_type,
        transaction_type="CREDIT",
        reference=reference,
    ).exists():
        return None

    # Find the employee's approved appointment date.
    appointment = ServiceEvent.objects.filter(
        employee_cen=employee.cen,
        event_type="APPOINTMENT",
        status="APPROVED",
        effective_date__lte=period_end,
    ).order_by("effective_date").first()

    if not appointment:
        raise ValidationError(
            "No approved appointment found for this employee."
        )

    duty_start = max(period_start, appointment.effective_date)

    if duty_start > period_end:
        return None

    total_period_days = (period_end - period_start).days + 1
    eligible_days = (period_end - duty_start).days + 1

    if leave_type.code == "EL":
        # Count sanctioned LWA days falling within the eligible period.
        lwa_applications = LeaveApplication.objects.filter(
            employee=employee,
            leave_type__code="LWA",
            status="SANCTIONED",
            from_date__lte=period_end,
            to_date__gte=duty_start,
        )

        lwa_days = 0
        for application in lwa_applications:
            overlap_start = max(duty_start, application.from_date)
            overlap_end = min(period_end, application.to_date)
            lwa_days += (overlap_end - overlap_start).days + 1

        duty_days = max(0, eligible_days - lwa_days)

        if duty_days <= 0:
            return None

        # Proportional credit based on eligible duty days.
        credit_days = (
            leave_type.accrual_rate
            * Decimal(duty_days)
            / Decimal(total_period_days)
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    else:
        # HPL is credited separately based on configured accrual rate
        credit_days = (
            leave_type.accrual_rate
            * Decimal(eligible_days)
            / Decimal(total_period_days)
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    # Respect the configured maximum accumulation.
    if leave_type.maximum_accumulation is not None:
        current_balance = calculate_leave_balance(
            employee,
            leave_type,
            period_end,
        )

        remaining_capacity = (
            leave_type.maximum_accumulation - current_balance
        )

        credit_days = min(credit_days, remaining_capacity)

    if credit_days <= 0:
        return None

    return LeaveTransaction.objects.create(
        employee=employee,
        leave_type=leave_type,
        transaction_type="CREDIT",
        days=credit_days,
        effective_date=period_end,
        reference=reference,
        remarks=(
            f"{leave_type.name} accrual for "
            f"{period_start} to {period_end}"
        ),
        created_by=created_by,
    )


# =========================================================
# 14. COMPLETE YEAR-END PROCESSING
# =========================================================

@transaction.atomic
def process_year_end(employee, year, created_by=None):
    """
    Perform complete year-end processing for an employee:
    1. Lapse leave for types configured with lapses_at_year_end=True (e.g. Casual Leave).
    2. Process Earned Leave (EL) accrual credit.
    3. Process Half Pay Leave (HPL) accrual credit separately.
    4. Rebuild balance snapshots.
    All operations are strictly idempotent.
    """
    period_start = date(year, 1, 1)
    period_end = date(year, 12, 31)

    # 1. Year-end lapse (e.g. Casual Leave)
    lapse_transactions = process_year_end_lapse(
        employee=employee,
        year=year,
        created_by=created_by,
    )

    # 2. EL accrual
    accrual_transactions = []
    el_type = LeaveType.objects.filter(
        code="EL",
        is_active=True,
    ).exclude(accrual_method="NONE").first()

    if el_type and el_type.accrual_rate > 0:
        try:
            el_tx = process_leave_accrual(
                employee=employee,
                leave_type=el_type,
                period_start=period_start,
                period_end=period_end,
                created_by=created_by,
            )
            if el_tx:
                accrual_transactions.append(el_tx)
        except ValidationError:
            pass

    # 3. HPL accrual (credited separately)
    hpl_type = LeaveType.objects.filter(
        code="HPL",
        is_active=True,
    ).exclude(accrual_method="NONE").first()

    if hpl_type and hpl_type.accrual_rate > 0:
        try:
            hpl_tx = process_leave_accrual(
                employee=employee,
                leave_type=hpl_type,
                period_start=period_start,
                period_end=period_end,
                created_by=created_by,
            )
            if hpl_tx:
                accrual_transactions.append(hpl_tx)
        except ValidationError:
            pass

    # 4. Rebuild balance snapshots
    rebuild_leave_balance_snapshot(employee, as_of_date=period_end)

    return {
        "lapse_transactions": lapse_transactions,
        "accrual_transactions": accrual_transactions,
    }
