
from rest_framework import serializers

from .models import (
    LeaveType,
    LeaveTransaction,
    LeaveApplication,
    AttendanceRecord,
)


class LeaveTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = LeaveType
        fields = "__all__"


class LeaveTransactionSerializer(serializers.ModelSerializer):
    employee_cen = serializers.CharField(source="employee.cen", read_only=True)
    leave_type_code = serializers.CharField(source="leave_type.code", read_only=True)
    leave_type_name = serializers.CharField(source="leave_type.name", read_only=True)

    class Meta:
        model = LeaveTransaction
        fields = (
            "id",
            "employee_cen",
            "leave_type_code",
            "leave_type_name",
            "transaction_type",
            "days",
            "effective_date",
            "reference",
            "remarks",
            "created_at",
        )


class LeaveApplicationSerializer(serializers.ModelSerializer):
    employee_cen = serializers.CharField(source="employee.cen", read_only=True)
    employee_name = serializers.CharField(source="employee.full_name", read_only=True)
    leave_type_code = serializers.CharField(source="leave_type.code", read_only=True)
    leave_type_name = serializers.CharField(source="leave_type.name", read_only=True)

    class Meta:
        model = LeaveApplication
        fields = (
            "id",
            "employee",
            "employee_cen",
            "employee_name",
            "leave_type",
            "leave_type_code",
            "leave_type_name",
            "from_date",
            "to_date",
            "days",
            "is_half_day",
            "half_day_session",
            "reason",
            "status",
            "recommended_by",
            "sanctioned_by",
            "sanctioning_authority",
            "order_number",
            "applied_at",
            "updated_at",
        )
        read_only_fields = (
            "employee",
            "status",
            "recommended_by",
            "sanctioned_by",
            "applied_at",
            "updated_at",
        )


class LeaveApplicationCreateSerializer(serializers.Serializer):
    employee_cen = serializers.CharField()
    leave_type_code = serializers.CharField()
    from_date = serializers.DateField()
    to_date = serializers.DateField()
    days = serializers.DecimalField(max_digits=7, decimal_places=2)
    reason = serializers.CharField(required=False, allow_blank=True)
    is_half_day = serializers.BooleanField(required=False, default=False)
    half_day_session = serializers.CharField(
        required=False,
        allow_null=True,
        allow_blank=True,
    )


class AttendanceRecordSerializer(serializers.ModelSerializer):
    employee_cen = serializers.CharField(source="employee.cen", read_only=True)
    employee_name = serializers.CharField(source="employee.full_name", read_only=True)

    class Meta:
        model = AttendanceRecord
        fields = (
            "id",
            "employee",
            "employee_cen",
            "employee_name",
            "attendance_date",
            "status",
            "source",
            "source_reference",
            "remarks",
            "recorded_by",
            "created_at",
        )
        read_only_fields = ("recorded_by", "created_at")
