
from calendar import monthrange
from datetime import date
from decimal import Decimal

from django.db import models, transaction

from EMS.models import Employee

from .models import (
    PayComponent,
    PayComponentRate,
    PayrollRun,
    Payslip,
    PayslipLine,
)


class PayrollGenerationError(Exception):
    """Raised when a payroll run cannot be generated."""


def get_payroll_period_end(month, year):
    """Return the final date of the payroll month."""
    last_day = monthrange(year, month)[1]
    return date(year, month, last_day)


@transaction.atomic
def generate_payroll(payroll_run, user):
    """
    Generate payslips using FIXED component rates.

    Only ACTIVE employees belonging to the payroll society
    are included. All records are rolled back if generation fails.
    """

    payroll_run = PayrollRun.objects.select_for_update().get(
        pk=payroll_run.pk
    )

    if payroll_run.status != PayrollRun.Status.DRAFT:
        raise PayrollGenerationError(
            "Only DRAFT payroll runs can be generated."
        )

    if payroll_run.payslips.exists():
        raise PayrollGenerationError(
            "Payslips already exist for this payroll run."
        )

    period_end = get_payroll_period_end(
        payroll_run.month,
        payroll_run.year,
    )

    employees = list(
        Employee.objects.filter(
            society=payroll_run.society,
            status=Employee.EmployeeStatus.ACTIVE,
        ).order_by("id")
    )

    if not employees:
        raise PayrollGenerationError(
            f"No ACTIVE employees found for society "
            f"'{payroll_run.society}'."
        )

    components = list(
        PayComponent.objects.filter(
            is_active=True
        ).order_by("sequence", "id")
    )

    if not components:
        raise PayrollGenerationError(
            "No active pay components are configured."
        )

    unsupported = [
        component.code
        for component in components
        if component.calculation_method != "FIXED"
    ]

    if unsupported:
        raise PayrollGenerationError(
            "Only FIXED calculation is currently supported. "
            "Unsupported components: "
            + ", ".join(unsupported)
        )

    # Validate all component rates before creating payslips.
    component_rates = {}

    for component in components:
        rate = (
            PayComponentRate.objects.filter(
                component=component,
                effective_from__lte=period_end,
            )
            .filter(
                models.Q(effective_to__isnull=True)
                | models.Q(effective_to__gte=period_end)
            )
            .filter(
                applicable_scale="",
                applicable_designation="",
            )
            .order_by("-effective_from", "-id")
            .first()
        )

        if rate is None:
            raise PayrollGenerationError(
                f"No applicable rate found for component "
                f"'{component.code}' on {period_end}."
            )

        component_rates[component.id] = rate

    payslip_count = 0

    for employee in employees:
        payslip = Payslip.objects.create(
            payroll_run=payroll_run,
            employee=employee,
            snapshot={
                "employee_name": employee.full_name,
                "cen": employee.cen,
                "society": employee.society,
                "month": payroll_run.month,
                "year": payroll_run.year,
            },
        )

        gross = Decimal("0.00")
        deductions = Decimal("0.00")

        for component in components:
            rate = component_rates[component.id]
            amount = rate.value

            PayslipLine.objects.create(
                payslip=payslip,
                component=component,
                amount=amount,
                calculation_basis={
                    "method": "FIXED",
                    "rate_id": rate.id,
                    "effective_from": str(rate.effective_from),
                    "effective_to": (
                        str(rate.effective_to)
                        if rate.effective_to
                        else None
                    ),
                },
            )

            if component.component_type == "EARNING":
                gross += amount

            elif component.component_type == "DEDUCTION":
                deductions += amount

        payslip.gross = gross
        payslip.deductions = deductions
        payslip.net = gross - deductions

        payslip.save(
            update_fields=[
                "gross",
                "deductions",
                "net",
                "updated_at",
            ]
        )

        payslip_count += 1

    payroll_run.status = PayrollRun.Status.GENERATED
    payroll_run.generated_by = user

    payroll_run.save(
        update_fields=[
            "status",
            "generated_by",
            "updated_at",
        ]
    )

    return {
        "payroll_run_id": payroll_run.id,
        "society": payroll_run.society,
        "month": payroll_run.month,
        "year": payroll_run.year,
        "status": payroll_run.status,
        "employees_processed": payslip_count,
        "payslips_created": payslip_count,
    }
