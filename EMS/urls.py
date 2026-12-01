
from django.urls import path
from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("employees/", views.employee_list, name="employee_list"),
    path(
        "employees/<int:employee_id>/",
        views.employee_detail,
        name="employee_detail",
    ),
    path(
        "api/employees/",
        views.employee_api,
        name="employee_api",
    ),
    path(
        "api/employees/<int:employee_id>/",
        views.employee_detail_api,
        name="employee_detail_api",
    ),
    path(
        "employees/<int:employee_id>/addresses/add/",
        views.employee_address_add,
        name="employee_address_add",
    ),
]
