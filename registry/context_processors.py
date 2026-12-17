# A context processor adds a value to EVERY template (it is listed in settings.TEMPLATES).
# Works out which staff tab is active, so base.html can highlight it.
STAFF_TABS = {
    "dashboard": "dashboard",
    "case_list": "cases", "case_open": "cases", "case_detail": "cases", "payment_add": "cases",
    "project_list": "projects", "project_add": "projects",
    "application_list": "applications", "application_detail": "applications",
    "parcel_list": "parcels", "parcel_add": "parcels", "parcel_delete": "parcels",
    "owner_list": "owners", "owner_add": "owners", "owner_delete": "owners",
    "location_list": "locations", "location_add": "locations", "location_delete": "locations",
}


def staff_page(request):
    match = getattr(request, "resolver_match", None)
    return {"staff_page": STAFF_TABS.get(match.url_name) if match else None}
