"""Routes for the property and vehicle registers."""

from django.urls import path

from ledgerax.assettax import views

app_name = "assettax"

urlpatterns = [
    path("property-vehicles/", views.index, name="index"),
    path("property-vehicles/properties/new/", views.property_form, name="property_create"),
    path("property-vehicles/properties/<int:pk>/", views.property_detail, name="property"),
    path("property-vehicles/properties/<int:pk>/edit/", views.property_form, name="property_edit"),
    path(
        "property-vehicles/properties/<int:pk>/assessments/new/",
        views.assessment_form,
        name="assessment_create",
    ),
    path("property-vehicles/assessments/<int:pk>/", views.assessment_edit, name="assessment"),
    path(
        "property-vehicles/assessments/<int:pk>/book/",
        views.assessment_book,
        name="assessment_book",
    ),
    path("property-vehicles/vehicles/new/", views.vehicle_form, name="vehicle_create"),
    path("property-vehicles/vehicles/<int:pk>/", views.vehicle_detail, name="vehicle"),
    path("property-vehicles/vehicles/<int:pk>/edit/", views.vehicle_form, name="vehicle_edit"),
    path("property-vehicles/vehicles/<int:pk>/book/", views.vehicle_book, name="vehicle_book"),
]
