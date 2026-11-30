from django.urls import path

from .api import (
    LeaveBalanceView,
    LeaveLedgerView,
    LeaveApplicationListCreateView,
    LeaveApplicationActionView,
    AttendanceBulkView,
    AttendanceListView,
    YearEndProcessingView,
)

urlpatterns = [
    path(
        "employees/<str:cen>/leave-balance",
        LeaveBalanceView.as_view(),
        name="leave-balance",
    ),
    path(
        "employees/<str:cen>/leave-ledger",
        LeaveLedgerView.as_view(),
        name="leave-ledger",
    ),
    path(
        "leave-applications",
        LeaveApplicationListCreateView.as_view(),
        name="leave-applications",
    ),
    path(
        "leave-applications/<int:pk>/<str:action>",
        LeaveApplicationActionView.as_view(),
        name="leave-application-action",
    ),
    path(
        "attendance/bulk",
        AttendanceBulkView.as_view(),
        name="attendance-bulk",
    ),
    path(
        "attendance",
        AttendanceListView.as_view(),
        name="attendance-list",
    ),
    path(
        "leave/year-end-processing",
        YearEndProcessingView.as_view(),
        name="year-end-processing",
    ),
]