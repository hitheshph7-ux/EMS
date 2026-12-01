
from django.contrib import admin
from django.urls import include, path

from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularSwaggerView,
)

from accounts.views import CurrentUserView
from EMS.views import home


urlpatterns = [
    path("", home, name="home"),
    path("admin/", admin.site.urls),

    # Employee Management System
    path("api/", include("EMS.urls")),

    # Authentication
    path("api/auth/", include("accounts.urls")),

    # Current user
    path("api/me", CurrentUserView.as_view(), name="current-user"),

    # Society APIs
    path("api/", include("societies.urls")),

    # Payroll APIs - Module 5
    path("api/payroll/", include("payroll.urls")),

    # API documentation
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path(
        "api/docs/",
        SpectacularSwaggerView.as_view(url_name="schema"),
        name="swagger-ui",
    ),
]
