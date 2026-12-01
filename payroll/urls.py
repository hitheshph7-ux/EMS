from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    PayComponentViewSet,
    PayComponentRateViewSet,
    PayrollRunViewSet,
    PayslipViewSet,
    PayslipLineViewSet,
    ArrearItemViewSet,
)

router = DefaultRouter()

router.register(
    "components",
    PayComponentViewSet,
    basename="pay-component",
)

router.register(
    "component-rates",
    PayComponentRateViewSet,
    basename="pay-component-rate",
)

router.register(
    "runs",
    PayrollRunViewSet,
    basename="payroll-run",
)

router.register(
    "payslips",
    PayslipViewSet,
    basename="payslip",
)

router.register(
    "payslip-lines",
    PayslipLineViewSet,
    basename="payslip-line",
)

router.register(
    "arrears",
    ArrearItemViewSet,
    basename="arrear-item",
)

urlpatterns = [
    path("", include(router.urls)),
]