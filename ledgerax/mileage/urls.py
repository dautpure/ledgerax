"""Routes for the mileage log."""

from django.urls import path

from ledgerax.mileage import views

app_name = "mileage"

urlpatterns = [
    path("mileage/", views.log, name="log"),
    path("mileage/<int:year>/", views.log, name="log_year"),
    path("mileage/<int:year>/book/", views.book, name="book"),
    path("mileage/claims/<int:pk>/undo/", views.undo, name="undo"),
    path("mileage/trips/<int:pk>/", views.trip_edit, name="trip"),
    path("mileage/vehicles/new/", views.car_form, name="car_create"),
    path("mileage/vehicles/<int:pk>/", views.car_form, name="car"),
    path("mileage/vehicles/<int:pk>/print/<int:year>/", views.car_print, name="print"),
    path("mileage/addresses/", views.addresses, name="addresses"),
    path("mileage/here/", views.here, name="here"),
    path("mileage/distance/", views.distance, name="distance"),
]
