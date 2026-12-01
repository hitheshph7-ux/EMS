
from django.contrib import admin
from .models import (
    PayComponent,
    PayComponentRate,
    PayrollRun,
    Payslip,
    PayslipLine,
    ArrearItem,
)


@admin.register(PayComponent)
class PayComponentAdmin(admin.ModelAdmin):
    list_display = (
        "code",
        "name",
        "component_type",
        "calculation_method",
        "sequence",
        "is_active",
    )
    list_filter = (
        "component_type",
        "calculation_method",
        "is_active",
    )
    search_fields = ("code", "name")


@admin.register(PayComponentRate)
class PayComponentRateAdmin(admin.ModelAdmin):
    list_display = (
        "component",
        "effective_from",
        "effective_to",
        "value",
        "applicable_scale",
        "applicable_designation",
    )
    list_filter = (
        "component",
        "effective_from",
    )
    search_fields = (
        "component__code",
        "component__name",
        "order_reference",
    )


@admin.register(PayrollRun)
class PayrollRunAdmin(admin.ModelAdmin):
    list_display = (
        "society",
        "month",
        "year",
        "status",
        "generated_by",
        "approved_by",
        "created_at",
    )
    list_filter = (
        "status",
        "month",
        "year",
        "society",
    )
    search_fields = ("society",)
    readonly_fields = (
        "created_at",
        "updated_at",
        "locked_at",
    )


@admin.register(Payslip)
class PayslipAdmin(admin.ModelAdmin):
    list_display = (
        "employee",
        "payroll_run",
        "gross",
        "deductions",
        "net",
        "created_at",
    )
    list_filter = (
        "payroll_run",
        "created_at",
    )
    search_fields = (
        "employee__full_name",
        "employee__cen",
    )
    readonly_fields = (
        "created_at",
        "updated_at",
    )


@admin.register(PayslipLine)
class PayslipLineAdmin(admin.ModelAdmin):
    list_display = (
        "payslip",
        "component",
        "amount",
        "created_at",
    )
    list_filter = (
        "component",
        "created_at",
    )
    search_fields = (
        "payslip__employee__full_name",
        "payslip__employee__cen",
        "component__name",
        "component__code",
    )
    readonly_fields = ("created_at",)


@admin.register(ArrearItem)
class ArrearItemAdmin(admin.ModelAdmin):
    list_display = (
        "employee",
        "component",
        "period_month",
        "period_year",
        "amount",
        "paid_amount",
        "status",
        "created_at",
    )
    list_filter = (
        "status",
        "period_month",
        "period_year",
        "component",
    )
    search_fields = (
        "employee__full_name",
        "employee__cen",
        "component__name",
        "component__code",
        "reference",
    )
    readonly_fields = (
        "created_at",
        "updated_at",
    )
