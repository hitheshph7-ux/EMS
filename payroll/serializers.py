
from decimal import Decimal

from rest_framework import serializers

from .models import (
    PayComponent,
    PayComponentRate,
    PayrollRun,
    Payslip,
    PayslipLine,
    ArrearItem,
)


class PayComponentSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayComponent
        fields = "__all__"
        read_only_fields = (
            "id",
            "created_at",
            "updated_at",
        )


class PayComponentRateSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayComponentRate
        fields = "__all__"
        read_only_fields = (
            "id",
            "created_at",
            "updated_at",
        )


class PayrollRunSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayrollRun
        fields = "__all__"
        read_only_fields = (
            "id",
            "status",
            "generated_by",
            "approved_by",
            "locked_at",
            "paid_by",
            "paid_at",
            "created_at",
            "updated_at",
        )


class PayslipSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payslip
        fields = "__all__"
        read_only_fields = (
            "id",
            "payroll_run",
            "employee",
            "snapshot",
            "gross",
            "deductions",
            "net",
            "created_at",
            "updated_at",
        )


class PayslipLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayslipLine
        fields = "__all__"
        read_only_fields = (
            "id",
            "payslip",
            "component",
            "amount",
            "calculation_basis",
            "created_at",
        )


class ArrearItemSerializer(serializers.ModelSerializer):
    balance = serializers.SerializerMethodField()

    class Meta:
        model = ArrearItem
        fields = "__all__"
        read_only_fields = (
            "id",
            "paid_amount",
            "status",
            "balance",
            "created_at",
            "updated_at",
        )

    def get_balance(self, obj):
        return obj.balance


class ArrearPaymentSerializer(serializers.Serializer):
    amount = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.01"),
    )
