
from django.contrib import admin
from django.urls import include, path

from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularSwaggerView,
)

from accounts.views import CurrentUserView

urlpatterns = [
    path("admin/", admin.site.urls),

    # Module 3 website pages
    path("", include("EMS.urls")),

    # Module 3 APIs
    path("api/", include("EMS.api_urls")),

    # Authentication APIs
    path("api/auth/", include("accounts.urls")),

    # Current user profile API
    path("api/me", CurrentUserView.as_view(), name="current-user"),

    # Society and master-data APIs
    path("api/", include("societies.urls")),

    # API documentation
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path(
        "api/docs/",
        SpectacularSwaggerView.as_view(url_name="schema"),
        name="swagger-ui",
    ),

    path("api/", include("leave_attendance.urls")),
]