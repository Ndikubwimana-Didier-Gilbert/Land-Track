"""
Views of the "registry" app. A view receives a request and returns a page (or a redirect).

Every view follows the pattern from the class:
  1. read the data it needs (get_object_or_404 if the record must exist),
  2. on GET: show an empty or filled form; on POST: check the form with is_valid(),
  3. if valid: save, show a message, and redirect (so refreshing the page does not save twice),
  4. otherwise: render the template again, with the form and its error messages.

Views marked @staff_required are only for signed-in land office staff (see decorators.py).
"""
import os

from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import FileResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from cases.models import (
    PAYMENT_DEADLINE_DAYS, WARNING_DAYS, Case, Claim, ClaimDocument, Payment,
)
from cases.validators import SCAN_CONTENT_TYPES

from .decorators import confirm_delete, staff_required
from .forms import (
    ApplicationChecksForm, ApplicationDocumentForm, ApplicationForm, ApproveApplicationForm,
    LocationForm, OwnerForm, OwnershipFormSet, ParcelForm, RejectApplicationForm, TrackApplicationForm,
)
from .models import (
    DISTRICTS, Application, ApplicationDocument, Location, Owner, Ownership, Parcel, sha256_of,
)

# ---------------------------------------------------------------- public zone


def papers_to_bring():
    """Rows for the home page "Papers to bring" table.

    Built from Claim.required_documents(), the same rule that makes each claimant's
    checklist, so the home page can never disagree with what the land office asks for.
    """
    R = Claim.Relationship
    groups = [
        ("Registered owner", [R.REGISTERED_OWNER]),
        ("Spouse", [R.SPOUSE]),
        ("Child, sibling or other heir", [R.CHILD, R.SIBLING, R.OTHER_HEIR]),
        ("Anyone else, for example a buyer", [R.OTHER]),
    ]
    labels = dict(ClaimDocument.DocType.choices)
    everyone = set(Claim(relationship=R.OTHER).required_documents()) & set(
        Claim(relationship=R.REGISTERED_OWNER).required_documents())
    rows = [("Everyone", [labels[d] for d in sorted(everyone)])]
    for who, relationships in groups:
        papers = [d for d in Claim(relationship=relationships[0]).required_documents() if d not in everyone]
        rows.append((who, [labels[d] for d in papers]))
    plain = set(Claim(relationship=R.REGISTERED_OWNER).required_documents())
    married = [d for d in Claim(relationship=R.REGISTERED_OWNER, is_married=True).required_documents()
               if d not in plain]
    rows.append(("Also, if you are married", [labels[d] for d in married]))
    return rows


# Home page. Its statistics are loaded later by JavaScript from api_stats (AJAX).
def home(request):
    return render(request, "public/home.html", {
        "papers": papers_to_bring(),
        "deadline_days": PAYMENT_DEADLINE_DAYS,
        "warning_from": PAYMENT_DEADLINE_DAYS - WARNING_DAYS,
    })


# AJAX: this view returns JSON data, not HTML. static/js/home-stats.js calls it with fetch()
# and puts the numbers into the home page without reloading it.
def api_stats(request):
    """JSON statistics for the home page, loaded with AJAX (fetch)."""
    open_cases = list(Case.objects.exclude(stage__in=Case.FINISHED_STAGES))
    return JsonResponse({
        "open_cases": len(open_cases),
        "on_hold_cases": sum(1 for c in open_cases if c.hold_reasons()),
        "overdue_cases": sum(1 for c in open_cases if c.is_overdue),
        "paid_to_families": int(Payment.objects.aggregate(total=Sum("amount"))["total"] or 0),
    })


# Public form: a citizen asks to register land.
# "request.POST or None" gives an empty form on GET and a filled form on POST.
# request.FILES holds the uploaded papers (the form tag needs enctype="multipart/form-data").
def apply(request):
    form = ApplicationForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        # transaction.atomic: the application and its papers are saved together.
        # If saving one paper fails, nothing is saved at all.
        with transaction.atomic():
            application = form.save()
            for doc_type, upload in form.uploaded_papers():
                save_paper(application, doc_type, upload, user=None)
        return render(request, "public/apply_done.html", {"application": application})
    return render(request, "public/apply.html", {"form": form})


# Public page: find an application by its reference (a GET form, so the reference is in the URL).
def track_application(request):
    form = TrackApplicationForm(request.GET or None)
    application = None
    searched = False
    if form.is_valid():
        searched = True
        reference = form.cleaned_data["reference"].strip().upper()
        # .first() returns None instead of raising an error when nothing matches.
        application = Application.objects.filter(reference=reference).first()
    missing = []
    if application:
        missing = [ApplicationDocument.DocType(d).label for d in application.missing_documents()]
    return render(request, "public/track_application.html",
                  {"form": form, "application": application, "searched": searched, "missing": missing})


# ---------------------------------------------------------------- staff: applications


@staff_required
# select_related loads each application's location and officer in the same database query
# (the same idea as User.objects.select_related("profile") in the class project).
def application_list(request):
    status = request.GET.get("status", "")
    applications = Application.objects.select_related("location", "processed_by")
    if status:
        applications = applications.filter(status=status)
    return render(request, "staff/application_list.html", {
        "applications": applications, "status": status,
        "statuses": Application.Status.choices,
    })


# Helper used by two views: the public form and the officer's "Add paper" form.
def save_paper(application, doc_type, upload, user):
    """Store (or replace) one paper of an application, with its fingerprint."""
    fingerprint = sha256_of(upload)
    upload.seek(0)
    old = application.documents.filter(doc_type=doc_type).first()
    if old:
        old.delete()  # also deletes the old file
    return ApplicationDocument.objects.create(application=application, doc_type=doc_type, scan=upload,
                                              scan_sha256=fingerprint, uploaded_by=user)


@staff_required
# One application. The page has four small forms (checks, add paper, approve, reject).
# Each submit button has a name, so we know which form was sent: "checks" in request.POST, etc.
def application_detail(request, pk):
    application = get_object_or_404(Application, pk=pk)
    approve_form = ApproveApplicationForm(initial={"upi": application.upi})
    reject_form = RejectApplicationForm()
    checks_form = ApplicationChecksForm(instance=application)
    paper_form = ApplicationDocumentForm()

    if request.method == "POST" and application.status == Application.Status.SUBMITTED:
        if "checks" in request.POST:
            checks_form = ApplicationChecksForm(request.POST, instance=application)
            if checks_form.is_valid():
                # commit=False: build the object but do not save yet, so we can add who ticked the checks
                # and when (the same trick as post.author = author in the class project).
                application = checks_form.save(commit=False)
                application.checked_by = request.user
                application.checked_at = timezone.now()
                application.save()
                messages.success(request, "Checks saved.")
                return redirect("registry:application_detail", pk=pk)
        elif "add_paper" in request.POST:
            paper_form = ApplicationDocumentForm(request.POST, request.FILES)
            if paper_form.is_valid():
                document = save_paper(application, paper_form.cleaned_data["doc_type"],
                                      paper_form.cleaned_data["scan"], user=request.user)
                messages.success(request, f"{document.get_doc_type_display()} added.")
                return redirect("registry:application_detail", pk=pk)
        elif "approve" in request.POST:
            approve_form = ApproveApplicationForm(request.POST)
            blockers = application.approval_blockers()
            if blockers:
                messages.error(request, "This application cannot be approved yet: " + "; ".join(blockers) + ".")
            elif approve_form.is_valid():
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
        "checks_form": checks_form, "paper_form": paper_form,
        "documents": application.documents.select_related("uploaded_by"),
        "missing": [ApplicationDocument.DocType(d).label for d in application.missing_documents()],
        "blockers": application.approval_blockers(), "warnings": application.warnings(),
    })


@staff_required
# Papers are private, so they are never served as normal media files.
# Only this view (staff only) sends them, as a file download.
def application_scan(request, pk):
    """Send an application paper to signed-in staff only. Papers are never public files."""
    document = get_object_or_404(ApplicationDocument.objects.select_related("application"), pk=pk)
    ext = os.path.splitext(document.scan.name)[1].lower()
    response = FileResponse(document.scan.open("rb"),
                            filename=f"{document.application.reference}-{document.doc_type}{ext}",
                            content_type=SCAN_CONTENT_TYPES.get(ext, "application/octet-stream"))
    response["Cache-Control"] = "private, no-store"
    return response


# Approving creates three records at once: the owner (or reuses one with the same ID),
# the parcel, and a 100% ownership row. @transaction.atomic: all three, or none.
@transaction.atomic
def approve_application(application, upi, user):
    """Approving creates (or reuses) the owner and registers the parcel at 100% ownership."""
    # get_or_create returns the existing owner with this national ID, or creates a new one.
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
# annotate(parcel_count=Count("parcels")) adds a calculated column: how many parcels each owner has.
# Q(...) | Q(...) means OR: match the name OR the start of the ID.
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
# confirm_delete (decorators.py) shows "Are you sure?" on GET and deletes on POST.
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
# prefetch_related("ownerships__owner") loads all owners of all listed parcels in one extra query,
# instead of one query per parcel.
def parcel_list(request):
    district = request.GET.get("district", "")
    parcels = Parcel.objects.select_related("location").prefetch_related("ownerships__owner")
    if district:
        parcels = parcels.filter(location__district=district)
    districts = Location.objects.values_list("district", flat=True).distinct().order_by("district")
    return render(request, "staff/parcel_list.html",
                  {"parcels": parcels, "district": district, "districts": districts})


@staff_required
# A parcel and its owners are added on one page: the parcel form plus a formset
# (a group of small ownership forms, one row per owner and share).
def parcel_add(request):
    form = ParcelForm(request.POST or None)
    formset = OwnershipFormSet(request.POST or None)
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            parcel = form.save()
            # Tell the ownership rows which parcel they belong to, then save them.
            formset.instance = parcel
            formset.save()
        messages.success(request, f"Parcel {parcel.upi} registered.")
        return redirect("registry:parcel_list")
    return render(request, "staff/parcel_form.html", {"form": form, "formset": formset})


@staff_required
def parcel_delete(request, pk):
    return confirm_delete(request, get_object_or_404(Parcel, pk=pk), "registry:parcel_list", "Parcel")
