from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from cases.models import Case

from .decorators import confirm_delete, staff_required
from .forms import (
    ApplicationForm, ApproveApplicationForm, LocationForm, OwnerForm, OwnershipFormSet,
    ParcelForm, RejectApplicationForm, TrackApplicationForm,
)
from .models import DISTRICTS, Application, Location, Owner, Ownership, Parcel

# ---------------------------------------------------------------- public zone


def home(request):
    return render(request, "public/home.html")


def api_stats(request):
    """JSON statistics for the home page, loaded with AJAX (fetch)."""
    open_cases = [c for c in Case.objects.exclude(stage__in=[Case.Stage.PAID, Case.Stage.CLOSED])]
    return JsonResponse({
        "parcels": Parcel.objects.count(),
        "applications": Application.objects.count(),
        "open_cases": len(open_cases),
        "overdue_cases": sum(1 for c in open_cases if c.is_overdue),
    })


def apply(request):
    form = ApplicationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        application = form.save()
        return render(request, "public/apply_done.html", {"application": application})
    return render(request, "public/apply.html", {"form": form})


def track_application(request):
    form = TrackApplicationForm(request.GET or None)
    application = None
    searched = False
    if form.is_valid():
        searched = True
        reference = form.cleaned_data["reference"].strip().upper()
        application = Application.objects.filter(reference=reference).first()
    return render(request, "public/track_application.html",
                  {"form": form, "application": application, "searched": searched})


# ---------------------------------------------------------------- staff: applications


@staff_required
def application_list(request):
    status = request.GET.get("status", "")
    applications = Application.objects.select_related("location", "processed_by")
    if status:
        applications = applications.filter(status=status)
    return render(request, "staff/application_list.html", {
        "applications": applications, "status": status,
        "statuses": Application.Status.choices,
    })


@staff_required
def application_detail(request, pk):
    application = get_object_or_404(Application, pk=pk)
    approve_form = ApproveApplicationForm()
    reject_form = RejectApplicationForm()

    if request.method == "POST" and application.status == Application.Status.SUBMITTED:
        if "approve" in request.POST:
            approve_form = ApproveApplicationForm(request.POST)
            if approve_form.is_valid():
                approve_application(application, approve_form.cleaned_data["upi"], request.user)
                messages.success(request, f"{application.reference} approved; parcel "
                                          f"{application.parcel.upi} registered.")
                return redirect("registry:application_detail", pk=pk)
        elif "reject" in request.POST:
            reject_form = RejectApplicationForm(request.POST)
            if reject_form.is_valid():
                application.status = Application.Status.REJECTED
                application.rejection_reason = reject_form.cleaned_data["reason"]
                application.processed_by = request.user
                application.processed_at = timezone.now()
                application.save()
                messages.success(request, f"{application.reference} rejected.")
                return redirect("registry:application_detail", pk=pk)

    return render(request, "staff/application_detail.html", {
        "application": application, "approve_form": approve_form, "reject_form": reject_form,
    })


@transaction.atomic
def approve_application(application, upi, user):
    """Approving creates (or reuses) the owner and registers the parcel at 100% ownership."""
    owner, _ = Owner.objects.get_or_create(
        national_id=application.national_id,
        defaults={"full_name": application.full_name, "phone": application.phone},
    )
    parcel = Parcel.objects.create(
        upi=upi, location=application.location,
        size_sqm=application.size_sqm, land_use=application.land_use,
    )
    Ownership.objects.create(parcel=parcel, owner=owner, share_percent=100)
    application.parcel = parcel
    application.status = Application.Status.APPROVED
    application.processed_by = user
    application.processed_at = timezone.now()
    application.save()
    return parcel


# ---------------------------------------------------------------- staff: owners


@staff_required
def owner_list(request):
    q = request.GET.get("q", "").strip()
    owners = Owner.objects.annotate(parcel_count=Count("parcels"))
    if q:
        owners = owners.filter(Q(full_name__icontains=q) | Q(national_id__startswith=q))
    return render(request, "staff/owner_list.html", {"owners": owners, "q": q})


@staff_required
def owner_add(request):
    form = OwnerForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        owner = form.save()
        messages.success(request, f"Owner {owner.full_name} added.")
        return redirect("registry:owner_list")
    return render(request, "staff/simple_form.html", {"form": form, "title": "Add owner",
                                                      "cancel_url": "registry:owner_list"})


@staff_required
def owner_delete(request, pk):
    return confirm_delete(request, get_object_or_404(Owner, pk=pk), "registry:owner_list", "Owner")


# ---------------------------------------------------------------- staff: locations


@staff_required
def location_list(request):
    district = request.GET.get("district", "")
    locations = Location.objects.annotate(parcel_count=Count("parcels"))
    if district:
        locations = locations.filter(district=district)
    return render(request, "staff/location_list.html", {
        "locations": locations, "district": district, "districts": DISTRICTS,
    })


@staff_required
def location_add(request):
    form = LocationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        location = form.save()
        messages.success(request, f"Location {location} added.")
        return redirect("registry:location_list")
    return render(request, "staff/simple_form.html", {"form": form, "title": "Add location",
                                                      "cancel_url": "registry:location_list"})


@staff_required
def location_delete(request, pk):
    return confirm_delete(request, get_object_or_404(Location, pk=pk),
                          "registry:location_list", "Location")


# ---------------------------------------------------------------- staff: parcels


@staff_required
def parcel_list(request):
    district = request.GET.get("district", "")
    parcels = Parcel.objects.select_related("location").prefetch_related("ownerships__owner")
    if district:
        parcels = parcels.filter(location__district=district)
    districts = Location.objects.values_list("district", flat=True).distinct().order_by("district")
    return render(request, "staff/parcel_list.html",
                  {"parcels": parcels, "district": district, "districts": districts})


@staff_required
def parcel_add(request):
    form = ParcelForm(request.POST or None)
    formset = OwnershipFormSet(request.POST or None)
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            parcel = form.save()
            formset.instance = parcel
            formset.save()
        messages.success(request, f"Parcel {parcel.upi} registered.")
        return redirect("registry:parcel_list")
    return render(request, "staff/parcel_form.html", {"form": form, "formset": formset})


@staff_required
def parcel_delete(request, pk):
    return confirm_delete(request, get_object_or_404(Parcel, pk=pk), "registry:parcel_list", "Parcel")
