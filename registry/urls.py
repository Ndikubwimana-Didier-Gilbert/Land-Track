from django.urls import path

from . import views

# app_name lets templates write {% url 'registry:apply' %}, so two apps can use the same names.
app_name = "registry"

urlpatterns = [
    # Public zone
    path("", views.home, name="home"),
    path("api/stats/", views.api_stats, name="api_stats"),
    path("apply/", views.apply, name="apply"),
    path("track/", views.track_application, name="track_application"),
    # Staff zone
    path("staff/applications/", views.application_list, name="application_list"),
    # <int:pk> takes a number from the address (for example /staff/applications/7/) and passes it to the view as pk.
    path("staff/applications/<int:pk>/", views.application_detail, name="application_detail"),
    path("staff/applications/papers/<int:pk>/", views.application_scan, name="application_scan"),
    path("staff/owners/", views.owner_list, name="owner_list"),
    path("staff/owners/add/", views.owner_add, name="owner_add"),
    path("staff/owners/<int:pk>/delete/", views.owner_delete, name="owner_delete"),
    path("staff/locations/", views.location_list, name="location_list"),
    path("staff/locations/add/", views.location_add, name="location_add"),
    path("staff/locations/<int:pk>/delete/", views.location_delete, name="location_delete"),
    path("staff/parcels/", views.parcel_list, name="parcel_list"),
    path("staff/parcels/add/", views.parcel_add, name="parcel_add"),
    path("staff/parcels/<int:pk>/delete/", views.parcel_delete, name="parcel_delete"),
]
