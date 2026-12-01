
from django.db import transaction
from django.utils import timezone

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .models import (
    PayComponent,
    PayComponentRate,
    PayrollRun,
    Payslip,
    PayslipLine,
    ArrearItem,
)

from .serializers import (
    PayComponentSerializer,
    PayComponentRateSerializer,
    PayrollRunSerializer,
    PayslipSerializer,
    PayslipLineSerializer,
    ArrearItemSerializer,
    ArrearPaymentSerializer,
)

from .services import (
    generate_payroll,
    PayrollGenerationError,
)


class PayComponentViewSet(viewsets.ModelViewSet):
    queryset = PayComponent.objects.all()
    serializer_class = PayComponentSerializer
    permission_classes = [IsAuthenticated]


class PayComponentRateViewSet(viewsets.ModelViewSet):
    queryset = PayComponentRate.objects.select_related(
        "component"
    ).all()
    serializer_class = PayComponentRateSerializer
    permission_classes = [IsAuthenticated]


class PayrollRunViewSet(viewsets.ModelViewSet):
    queryset = PayrollRun.objects.all()
    serializer_class = PayrollRunSerializer
    permission_classes = [IsAuthenticated]

    def create(self, request, *args, **kwargs):
        data = request.data.copy()

        if data.get("status") not in (None, "", "DRAFT"):
            return Response(
                {"message": "New payroll runs must start in DRAFT status."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return super().create(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        payroll_run = self.get_object()

        if payroll_run.status != PayrollRun.Status.DRAFT:
            return Response(
                {
                    "message": (
                        "Only DRAFT payroll runs can be edited."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        return self.update(request, *args, **kwargs)

    @action(detail=True, methods=["post"], url_path="generate")
    def generate(self, request, pk=None):
        payroll_run = self.get_object()

        try:
            result = generate_payroll(
                payroll_run=payroll_run,
                user=request.user,
            )

            return Response(
                {
                    "message": "Payroll generated successfully.",
                    "data": result,
                },
                status=status.HTTP_200_OK,
            )

        except PayrollGenerationError as error:
            return Response(
                {"message": str(error)},
                status=status.HTTP_400_BAD_REQUEST,
            )

    @action(detail=True, methods=["post"], url_path="approve")
    def approve(self, request, pk=None):
        with transaction.atomic():
            payroll_run = (
                PayrollRun.objects.select_for_update()
                .filter(pk=pk)
                .first()
            )

            if payroll_run is None:
                return Response(
                    {"message": "Payroll run not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )

            if payroll_run.status != PayrollRun.Status.GENERATED:
                return Response(
                    {
                        "message": (
                            "Only GENERATED payroll runs "
                            "can be approved."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            payroll_run.status = PayrollRun.Status.APPROVED
            payroll_run.approved_by = request.user
            payroll_run.locked_at = timezone.now()

            payroll_run.save(
                update_fields=[
                    "status",
                    "approved_by",
                    "locked_at",
                    "updated_at",
                ]
            )

        return Response(
            {
                "message": "Payroll approved successfully.",
                "data": PayrollRunSerializer(payroll_run).data,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"], url_path="mark-paid")
    def mark_paid(self, request, pk=None):
        with transaction.atomic():
            payroll_run = (
                PayrollRun.objects.select_for_update()
                .filter(pk=pk)
                .first()
            )

            if payroll_run is None:
                return Response(
                    {"message": "Payroll run not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )

            if payroll_run.status != PayrollRun.Status.APPROVED:
                return Response(
                    {
                        "message": (
                            "Only APPROVED payroll runs "
                            "can be marked as PAID."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            payroll_run.status = PayrollRun.Status.PAID
            payroll_run.paid_by = request.user
            payroll_run.paid_at = timezone.now()

            payroll_run.save(
                update_fields=[
                    "status",
                    "paid_by",
                    "paid_at",
                    "updated_at",
                ]
            )

        return Response(
            {
                "message": "Payroll marked as paid successfully.",
                "data": PayrollRunSerializer(payroll_run).data,
            },
            status=status.HTTP_200_OK,
        )


class PayslipViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Payslip.objects.select_related(
        "employee",
        "payroll_run",
    ).all()
    serializer_class = PayslipSerializer
    permission_classes = [IsAuthenticated]


class PayslipLineViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = PayslipLine.objects.select_related(
        "payslip",
        "component",
    ).all()
    serializer_class = PayslipLineSerializer
    permission_classes = [IsAuthenticated]


class ArrearItemViewSet(viewsets.ModelViewSet):
    queryset = ArrearItem.objects.select_related(
        "employee",
        "component",
    ).all()
    serializer_class = ArrearItemSerializer
    permission_classes = [IsAuthenticated]

    def create(self, request, *args, **kwargs):
        forbidden_fields = {"paid_amount", "status", "balance"}
        supplied = forbidden_fields.intersection(request.data.keys())

        if supplied:
            return Response(
                {
                    "message": (
                        "Payment amount and status are managed "
                        "through the payment endpoint."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        return super().create(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        arrear = self.get_object()

        protected_fields = {
            "paid_amount",
            "status",
            "balance",
        }

        supplied = protected_fields.intersection(request.data.keys())

        if supplied:
            return Response(
                {
                    "message": (
                        "Payment amount and status cannot be "
                        "edited directly."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if arrear.paid_amount > 0:
            financial_fields = {
                "employee",
                "employee_id",
                "component",
                "component_id",
                "period_month",
                "period_year",
                "amount",
            }

            if financial_fields.intersection(request.data.keys()):
                return Response(
                    {
                        "message": (
                            "Financial details cannot be changed "
                            "after an arrear payment."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        return self.update(request, *args, **kwargs)

    @action(detail=True, methods=["post"], url_path="record-payment")
    def record_payment(self, request, pk=None):
        payment_serializer = ArrearPaymentSerializer(
            data=request.data
        )

        if not payment_serializer.is_valid():
            return Response(
                payment_serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )

        payment_amount = payment_serializer.validated_data["amount"]

        with transaction.atomic():
            arrear = (
                ArrearItem.objects.select_for_update()
                .filter(pk=pk)
                .first()
            )

            if arrear is None:
                return Response(
                    {"message": "Arrear item not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )

            if arrear.status == ArrearItem.Status.CANCELLED:
                return Response(
                    {
                        "message": (
                            "Payment is not allowed for "
                            "cancelled arrears."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if arrear.status == ArrearItem.Status.PAID:
                return Response(
                    {
                        "message": (
                            "This arrear has already been paid."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            balance = arrear.balance

            if payment_amount > balance:
                return Response(
                    {
                        "message": (
                            "Payment exceeds the outstanding balance."
                        ),
                        "balance": str(balance),
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            arrear.paid_amount += payment_amount

            if arrear.paid_amount == arrear.amount:
                arrear.status = ArrearItem.Status.PAID
            else:
                arrear.status = ArrearItem.Status.PARTIALLY_PAID

            arrear.save(
                update_fields=[
                    "paid_amount",
                    "status",
                    "updated_at",
                ]
            )

        return Response(
            {
                "message": "Arrear payment recorded successfully.",
                "data": ArrearItemSerializer(arrear).data,
            },
            status=status.HTTP_200_OK,
        )
