
from datetime import date

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404

from rest_framework import serializers
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from drf_spectacular.utils import extend_schema

from EMS.models import Employee

from .models import (
    LeaveType,
    LeaveTransaction,
    LeaveApplication,
    AttendanceRecord,
)

from .serializers import (
    LeaveTransactionSerializer,
    LeaveApplicationSerializer,
    LeaveApplicationCreateSerializer,
    AttendanceRecordSerializer,
)

from .services import (
    calculate_leave_balance,
    get_employee_leave_balances,
    apply_leave,
    recommend_leave,
    sanction_leave,
    reject_leave,
    cancel_leave,
    record_attendance,
    process_year_end,
    process_year_end_lapse,
)


def handle_validation_error(error):
    detail = (
        error.message_dict
        if hasattr(error, "message_dict")
        else error.messages
    )
    raise serializers.ValidationError(detail)


def get_employee(cen):
    return get_object_or_404(Employee, cen=cen)


class LeaveBalanceView(APIView):
    permission_classes = (IsAdminUser,)

    def get(self, request, cen):
        employee = get_employee(cen)
        requested_date = request.query_params.get("as_of")

        try:
            as_of = (
                date.fromisoformat(requested_date)
                if requested_date
                else date.today()
            )
        except ValueError:
            raise serializers.ValidationError(
                {"as_of": "Use YYYY-MM-DD format."}
            )

        balances = get_employee_leave_balances(employee, as_of)

        return Response({
            "employee_cen": employee.cen,
            "employee_name": employee.full_name,
            "as_of": as_of,
            "balances": balances,
        })


class LeaveLedgerView(APIView):
    permission_classes = (IsAdminUser,)

    def get(self, request, cen):
        employee = get_employee(cen)

        transactions = LeaveTransaction.objects.filter(
            employee=employee
        ).select_related("leave_type").order_by(
            "effective_date", "id"
        )

        return Response(
            LeaveTransactionSerializer(transactions, many=True).data
        )


class LeaveApplicationListCreateView(APIView):
    permission_classes = (IsAdminUser,)

    def get(self, request):
        applications = LeaveApplication.objects.select_related(
            "employee", "leave_type"
        )

        society = request.query_params.get("society")
        status = request.query_params.get("status")
        from_date = request.query_params.get("from")
        to_date = request.query_params.get("to")

        if society:
            applications = applications.filter(employee__society=society)

        if status:
            applications = applications.filter(status=status)

        if from_date:
            applications = applications.filter(from_date__gte=from_date)

        if to_date:
            applications = applications.filter(to_date__lte=to_date)

        return Response(
            LeaveApplicationSerializer(applications, many=True).data
        )

    @extend_schema(
        request=LeaveApplicationCreateSerializer,
        responses={201: LeaveApplicationSerializer},
    )
    def post(self, request):
        data = request.data

        employee = get_employee(data.get("employee_cen"))

        leave_type = get_object_or_404(
            LeaveType,
            code=data.get("leave_type_code"),
            is_active=True,
        )

        try:
            application = apply_leave(
                employee=employee,
                leave_type=leave_type,
                from_date=date.fromisoformat(data.get("from_date")),
                to_date=date.fromisoformat(data.get("to_date")),
                days=data.get("days"),
                reason=data.get("reason", ""),
                is_half_day=data.get("is_half_day", False),
                half_day_session=data.get("half_day_session"),
            )

        except (DjangoValidationError, ValueError) as exc:
            if isinstance(exc, DjangoValidationError):
                handle_validation_error(exc)

            raise serializers.ValidationError(
                {"date": "Use YYYY-MM-DD format."}
            )

        return Response(
            LeaveApplicationSerializer(application).data,
            status=201,
        )


class LeaveApplicationActionView(APIView):
    permission_classes = (IsAdminUser,)

    def post(self, request, pk, action):
        application = get_object_or_404(LeaveApplication, pk=pk)

        try:
            if action == "recommend":
                application = recommend_leave(
                    application,
                    recommended_by=request.user,
                )

            elif action == "sanction":
                authority_id = request.data.get("sanctioning_authority")
                authority = None

                if authority_id:
                    from django.contrib.auth import get_user_model

                    User = get_user_model()
                    authority = get_object_or_404(User, pk=authority_id)

                application = sanction_leave(
                    application,
                    sanctioned_by=request.user,
                    sanctioning_authority=authority,
                    order_number=request.data.get("order_number", ""),
                )

            elif action == "reject":
                application = reject_leave(application)

            elif action == "cancel":
                application = cancel_leave(
                    application,
                    cancelled_by=request.user,
                )

            else:
                raise serializers.ValidationError(
                    {"action": "Invalid leave application action."}
                )

        except DjangoValidationError as exc:
            handle_validation_error(exc)

        except IntegrityError:
            raise serializers.ValidationError(
                {"detail": "Overlapping sanctioned leave is not allowed."}
            )

        return Response(LeaveApplicationSerializer(application).data)


class AttendanceBulkView(APIView):
    permission_classes = (IsAdminUser,)

    def post(self, request):
        attendance_date = request.data.get("attendance_date")
        society = request.data.get("society")
        records = request.data.get("records", [])

        try:
            attendance_date = date.fromisoformat(attendance_date)

        except (TypeError, ValueError):
            raise serializers.ValidationError(
                {"attendance_date": "Use YYYY-MM-DD format."}
            )

        if not society:
            raise serializers.ValidationError(
                {"society": "This field is required."}
            )

        if not isinstance(records, list) or not records:
            raise serializers.ValidationError(
                {"records": "Provide a non-empty list of attendance records."}
            )

        # Validate duplicate employee CENs within the incoming payload
        seen_cens = set()

        for item in records:
            cen = item.get("employee_cen")

            if not cen:
                raise serializers.ValidationError(
                    {"records": "employee_cen is required for each record."}
                )

            if cen in seen_cens:
                raise serializers.ValidationError(
                    {
                        "records": (
                            f"Duplicate employee CEN '{cen}' "
                            "in bulk attendance request."
                        )
                    }
                )

            seen_cens.add(cen)

        saved_records = []

        try:
            with transaction.atomic():
                for item in records:
                    cen = item.get("employee_cen")

                    try:
                        employee = Employee.objects.get(
                            cen=cen,
                            society=society,
                        )

                    except Employee.DoesNotExist:
                        raise DjangoValidationError(
                            f"Employee '{cen}' does not exist or "
                            f"does not belong to society '{society}'."
                        )

                    status_val = item.get("status")

                    if status_val not in AttendanceRecord.AttendanceStatus.values:
                        raise DjangoValidationError(
                            f"Invalid attendance status '{status_val}' "
                            f"for employee '{cen}'."
                        )

                    record = record_attendance(
                        employee=employee,
                        attendance_date=attendance_date,
                        status=status_val,
                        source=item.get("source", "MANUAL"),
                        source_reference=item.get("source_reference", ""),
                        remarks=item.get("remarks", ""),
                        recorded_by=request.user,
                    )

                    saved_records.append(record)

        except DjangoValidationError as exc:
            handle_validation_error(exc)

        return Response(
            AttendanceRecordSerializer(saved_records, many=True).data,
            status=201,
        )


class AttendanceListView(APIView):
    permission_classes = (IsAdminUser,)

    def get(self, request):
        records = AttendanceRecord.objects.select_related("employee")

        society = request.query_params.get("society")
        month = request.query_params.get("month")

        if society:
            records = records.filter(employee__society=society)

        if month:
            try:
                year_text, month_text = month.split("-")
                year = int(year_text)
                month_number = int(month_text)

                if not 1 <= month_number <= 12:
                    raise ValueError

                records = records.filter(
                    attendance_date__year=year,
                    attendance_date__month=month_number,
                )

            except ValueError:
                raise serializers.ValidationError(
                    {"month": "Use YYYY-MM format."}
                )

        return Response(
            AttendanceRecordSerializer(records, many=True).data
        )


class YearEndProcessingView(APIView):
    permission_classes = (IsAdminUser,)

    def post(self, request):
        try:
            year = int(request.data.get("year"))
            date(year, 12, 31)

        except (TypeError, ValueError):
            raise serializers.ValidationError(
                {"year": "Provide a valid year."}
            )

        total_lapses = 0
        total_accruals = 0

        with transaction.atomic():
            employees = Employee.objects.filter(cen__isnull=False)

            for employee in employees:
                summary = process_year_end(
                    employee=employee,
                    year=year,
                    created_by=request.user,
                )

                total_lapses += len(summary["lapse_transactions"])
                total_accruals += len(summary["accrual_transactions"])

        return Response({
            "year": year,
            "lapse_transactions_created": total_lapses,
            "accrual_transactions_created": total_accruals,
            "message": (
                "Year-end leave lapse and accrual processing completed."
            ),
        })
