"""
Views of the "cases" app. Same pattern as the class project:

    1. get the object (get_object_or_404) or build an empty form
    2. if request.method == "POST" and form.is_valid(): save, then redirect
    3. otherwise render() a template with a context dictionary

Public views (track_case) need no login. Every staff view has @staff_required.
Views that only change data have @require_POST, so they cannot be run by opening a link.
"""
import os

from django.contrib import messages
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from registry.decorators import staff_required
from registry.models import DISTRICTS, Application, Owner, Parcel

from .forms import (
    CaseOpenForm, CaseValuationForm, ClaimDetailsForm, ClaimForm, DocumentReceivedForm,
    ExtensionForm, PaymentArrangementsForm, PaymentForm, ProjectForm, StageForm, TrackCaseForm,
    ValuationItemForm, ValuationReportForm,
)
from .models import (
    Case, Claim, ClaimDocument, Payment, Project, ValuationItem, ValuationReport, log_event, sha256_of,
)
from .validators import SCAN_CONTENT_TYPES


# ---------------------------------------------------------------- public zone


def track_case(request):
    """Public case tracker. Never shows other people's names or IDs."""
    # GET form: the search is in the URL (?reference=...), like a search box.
    # "request.GET or None" keeps the form unbound (no errors shown) on the first visit.
    form = TrackCaseForm(request.GET or None)
    case = my_claim = None
    searched = False
    if form.is_valid():
        searched = True
        reference = form.cleaned_data["reference"].strip().upper()
        # select_related joins the project and parcel in the same SQL query (fewer queries).
        # .first() returns None instead of raising an error when nothing matches.
        case = (Case.objects.select_related("project", "parcel__location")
                .filter(reference=reference).first())
        national_id = form.cleaned_data["national_id"]
        if case and national_id:
            # Reverse one-to-many lookup: case.claims comes from related_name="claims" on Claim.case.
            my_claim = case.claims.filter(national_id=national_id).first()
    return render(request, "public/track_case.html", {
        "form": form, "case": case, "my_claim": my_claim, "searched": searched,
        "asked_for_claim": bool(form.is_valid() and form.cleaned_data["national_id"]),
    })


# ---------------------------------------------------------------- staff: dashboard


def sort_for_dashboard(cases):
    """Overdue first (most overdue at the top), then by days left, then not yet approved."""
    def key(case):
        if case.days_left is None:
            return (2, 0)
        # Python sorts tuples item by item: overdue (0) before on time (1), then fewest days left.
        return (0 if case.is_overdue else 1, case.days_left)
    return sorted(cases, key=key)


@staff_required
def dashboard(request):
    district = request.GET.get("district", "")
    open_cases = (Case.objects.select_related("project", "parcel__location")
                  .exclude(stage__in=Case.FINISHED_STAGES))
    if district:
        open_cases = open_cases.filter(parcel__location__district=district)
    open_cases = sort_for_dashboard(open_cases)
    return render(request, "staff/dashboard.html", {
        "counts": {
            "Parcels": Parcel.objects.count(),
            "Owners": Owner.objects.count(),
            "Pending applications": Application.objects.filter(
                status=Application.Status.SUBMITTED).count(),
            "Open cases": len(open_cases),
            "Overdue cases": sum(1 for c in open_cases if c.is_overdue),
        },
        "cases": open_cases,
        "district": district,
        "districts": DISTRICTS,
    })


# ---------------------------------------------------------------- staff: projects


@staff_required
def project_list(request):
    projects = Project.objects.all()
    return render(request, "staff/project_list.html", {"projects": projects})


@staff_required
def project_add(request):
    form = ProjectForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        project = form.save()
        messages.success(request, f"Project {project.name} added.")
        return redirect("cases:project_list")
    return render(request, "staff/simple_form.html",
                  {"form": form, "title": "Add project", "cancel_url": "cases:project_list"})


# ---------------------------------------------------------------- staff: cases


@staff_required
def case_list(request):
    cases = Case.objects.select_related("project", "parcel__location")
    district = request.GET.get("district", "")
    stage = request.GET.get("stage", "")
    overdue = request.GET.get("overdue") == "1"
    if district:
        cases = cases.filter(parcel__location__district=district)
    if stage:
        cases = cases.filter(stage=stage)
    cases = list(cases)
    if overdue:
        cases = [c for c in cases if c.is_overdue]
    return render(request, "staff/case_list.html", {
        "cases": sort_for_dashboard(cases), "district": district, "stage": stage,
        "overdue": overdue, "districts": DISTRICTS, "stages": Case.Stage.choices,
    })


@staff_required
def case_open(request):
    form = CaseOpenForm(request.POST or None, initial={"parcel": request.GET.get("parcel")})
    if request.method == "POST" and form.is_valid():
        # transaction.atomic(): either everything below is saved, or nothing is (no half-made case).
        with transaction.atomic():
            case = form.save()
            log_event(case, "Case opened", request.user)
            if case.approved_on:
                case.stage = Case.Stage.APPROVED
                case.save(update_fields=["stage"])
                log_event(case, "Valuation approved: 120-day clock started", request.user)
            # The parcel's registered owners become the first claimants.
            for ownership in case.parcel.ownerships.select_related("owner"):
                Claim.objects.create(
                    case=case, full_name=ownership.owner.full_name,
                    national_id=ownership.owner.national_id, phone=ownership.owner.phone,
                    relationship=Claim.Relationship.REGISTERED_OWNER,
                    share_percent=ownership.share_percent,
                )
        messages.success(request, f"Case {case.reference} opened with "
                                  f"{case.claims.count()} registered owner(s) as claimants.")
        return redirect("cases:case_detail", reference=case.reference)
    return render(request, "staff/simple_form.html",
                  {"form": form, "title": "Open compensation case",
                   "cancel_url": "cases:case_list"})


@staff_required
def case_detail(request, reference):
    case = get_object_or_404(Case.objects.select_related("project", "parcel__location"),
                             reference=reference)
    # prefetch_related loads all papers and payments of these claims in 2 extra queries,
    # instead of 2 queries per claimant inside the template loop.
    claims = case.claims.prefetch_related("documents", "payments")
    # One-to-one reverse access: case.valuation_report raises an error if no report exists yet,
    # so getattr(..., None) returns None in that case.
    report = getattr(case, "valuation_report", None)
    # The context dictionary: each key becomes a variable in the template.
    return render(request, "staff/case_detail.html", {
        "case": case,
        "claims": claims,
        "events": case.events.select_related("done_by"),
        "hold_reasons": case.hold_reasons(),
        "valuation_form": CaseValuationForm(instance=case),
        "extension_form": ExtensionForm(instance=case),
        "valuation_report": report,
        "report_form": ValuationReportForm(instance=report),
        "item_form": ValuationItemForm(),
        "arrangements_form": PaymentArrangementsForm(instance=case),
        "stage_form": StageForm(initial={"stage": case.stage}),
        "claim_form": ClaimForm(case=case),
        "today": timezone.localdate(),
        "can_pay": case.stage in (Case.Stage.READY, Case.Stage.PAID),
    })


def back_to_case(case):
    return redirect("cases:case_detail", reference=case.reference)


def show_form_errors(request, form):
    for field, errors in form.errors.items():
        label = form.fields[field].label if field in form.fields else ""
        for error in errors:
            messages.error(request, f"{label}: {error}" if label else error)


@staff_required
@require_POST
def case_valuation(request, reference):
    case = get_object_or_404(Case, reference=reference)
    was_approved = case.approved_on
    form = CaseValuationForm(request.POST, instance=case)
    if not form.is_valid():
        show_form_errors(request, form)
        return back_to_case(case)
    with transaction.atomic():
        case = form.save()
        log_event(case, "Valuation details updated", request.user,
                  note=f"Valuation {case.valuation_amount or '-'} RWF, approved on "
                       f"{case.approved_on or '-'}")
        if case.approved_on and not was_approved and case.stage == Case.Stage.VALUATION:
            case.stage = Case.Stage.APPROVED
            case.save(update_fields=["stage"])
            log_event(case, "Valuation approved: 120-day clock started", request.user)
    messages.success(request, "Valuation details saved.")
    return back_to_case(case)


@staff_required
@require_POST
def case_extension(request, reference):
    """Art. 37: record (or clear) an agreed extension and the 5% paid for it."""
    case = get_object_or_404(Case, reference=reference)
    form = ExtensionForm(request.POST, instance=case)
    if not form.is_valid():
        show_form_errors(request, form)
        return back_to_case(case)
    case = form.save()
    if case.extension_agreed_on:
        note = f"Until {case.extension_until:%d %b %Y}; 5% " + (
            f"paid on {case.extension_penalty_paid_on:%d %b %Y}" if case.extension_penalty_paid_on
            else "not yet paid")
        log_event(case, "Extension agreed (Art. 37)", request.user, note=note)
    else:
        log_event(case, "Extension removed", request.user)
    messages.success(request, "Extension details saved.")
    return back_to_case(case)


@staff_required
@require_POST
def case_arrangements(request, reference):
    """Art. 38: record where compensation must be paid."""
    case = get_object_or_404(Case, reference=reference)
    form = PaymentArrangementsForm(request.POST, instance=case)
    if not form.is_valid():
        show_form_errors(request, form)
        return back_to_case(case)
    case = form.save()
    destination = case.case_wide_destination
    log_event(case, "Payment arrangements updated (Art. 38)", request.user,
              note=Payment.Destination(destination).label if destination
              else "Each claimant's own account")
    messages.success(request, "Payment arrangements saved.")
    return back_to_case(case)


@staff_required
@require_POST
def case_stage(request, reference):
    case = get_object_or_404(Case, reference=reference)
    form = StageForm(request.POST)
    if not form.is_valid():
        show_form_errors(request, form)
        return back_to_case(case)
    new_stage = form.cleaned_data["stage"]
    if new_stage == case.stage:
        messages.info(request, "The case is already at that stage.")
        return back_to_case(case)
    error = case.stage_change_error(new_stage)
    if error:
        messages.error(request, error)
        return back_to_case(case)
    case.stage = new_stage
    if new_stage == Case.Stage.RETRACTED:
        case.retracted_on = timezone.localdate()
    case.save(update_fields=["stage", "retracted_on"])
    log_event(case, f"Stage changed to {case.get_stage_display()}", request.user,
              note=form.cleaned_data["note"])
    messages.success(request, f"Stage changed to {case.get_stage_display()}.")
    return back_to_case(case)


# ---------------------------------------------------------------- staff: claims


@staff_required
@require_POST
def claim_add(request, reference):
    case = get_object_or_404(Case, reference=reference)
    form = ClaimForm(request.POST, case=case)
    if not form.is_valid():
        show_form_errors(request, form)
        return back_to_case(case)
    with transaction.atomic():
        claim = form.save(commit=False)
        claim.case = case
        claim.save()
        log_event(case, f"Claimant added ({claim.get_relationship_display()})", request.user)
    messages.success(request, f"Claim by {claim.full_name} added.")
    return back_to_case(case)


@staff_required
@require_POST
def claim_status(request, pk):
    claim = get_object_or_404(Claim, pk=pk)
    new_status = request.POST.get("status")
    if new_status not in (Claim.Status.VERIFIED, Claim.Status.REJECTED, Claim.Status.PENDING):
        messages.error(request, "Unknown claim status.")
        return back_to_case(claim.case)
    if claim.payments.exists():
        messages.error(request, "This claimant has already received a payment; the claim cannot change.")
        return back_to_case(claim.case)
    reason = request.POST.get("reason", "").strip()
    if new_status == Claim.Status.REJECTED and not reason:
        messages.error(request, f"Give a reason for rejecting {claim.full_name}'s claim. "
                                "The claimant sees it, so they know what to correct.")
        return back_to_case(claim.case)
    claim.status = new_status
    claim.rejection_reason = reason if new_status == Claim.Status.REJECTED else ""
    claim.save(update_fields=["status", "rejection_reason"])
    note = f"{claim.full_name}. Reason: {reason}" if new_status == Claim.Status.REJECTED else claim.full_name
    log_event(claim.case, f"A claim was marked {claim.get_status_display().lower()}",
              request.user, note=note)
    messages.success(request, f"{claim.full_name}: {claim.get_status_display()}.")
    return back_to_case(claim.case)


@staff_required
@require_POST
def claim_details(request, pk):
    claim = get_object_or_404(Claim, pk=pk)
    form = ClaimDetailsForm(request.POST, instance=claim)
    if form.is_valid():
        form.save()
        log_event(claim.case, "Claimant details updated", request.user, note=claim.full_name)
        messages.success(request, f"Details for {claim.full_name} saved.")
    else:
        show_form_errors(request, form)
    return back_to_case(claim.case)


@staff_required
@require_POST
def document_update(request, pk):
    document = get_object_or_404(ClaimDocument.objects.select_related("claim__case"), pk=pk)
    case = document.claim.case
    if request.POST.get("status") == ClaimDocument.Status.MISSING:
        document.status = ClaimDocument.Status.MISSING
        document.received_on = None
        document.scan.delete(save=False)  # it was the wrong paper, so drop its scan too
        document.scan_sha256 = ""
        document.received_by = None
        document.save()
        log_event(case, f"Document marked missing: {document.get_doc_type_display()}",
                  request.user, note=document.claim.full_name)
        return back_to_case(case)

    form = DocumentReceivedForm(request.POST, request.FILES)
    if not form.is_valid():
        show_form_errors(request, form)
        return back_to_case(case)
    if document.status != ClaimDocument.Status.RECEIVED:
        document.received_by = request.user
    document.status = ClaimDocument.Status.RECEIVED
    document.received_on = form.cleaned_data["received_on"]
    upload = form.cleaned_data["scan"]
    if upload:
        document.scan.delete(save=False)  # replace any earlier scan
        document.scan_sha256 = sha256_of(upload)
        document.scan.save(upload.name, upload, save=False)
    document.save()
    action = f"Document received: {document.get_doc_type_display()}"
    log_event(case, action + (" (scan attached)" if upload else ""),
              request.user, note=document.claim.full_name)
    return back_to_case(case)


@staff_required
def document_scan(request, pk):
    """Send a scanned document to signed-in staff only. Scans are never public files."""
    document = get_object_or_404(ClaimDocument.objects.select_related("claim__case"), pk=pk)
    if not document.scan:
        raise Http404("No scan for this document.")
    ext = os.path.splitext(document.scan.name)[1].lower()
    filename = f"{document.claim.case.reference}-{document.doc_type}{ext}"
    response = FileResponse(document.scan.open("rb"), filename=filename,
                            content_type=SCAN_CONTENT_TYPES.get(ext, "application/octet-stream"))
    response["Cache-Control"] = "private, no-store"
    return response


@staff_required
def payment_add(request, pk):
    claim = get_object_or_404(Claim.objects.select_related("case"), pk=pk)
    case = claim.case
    # Guard checks: each rule that fails shows a message and sends the officer back.
    # Only when all pass do we show the payment form.
    if claim.status != Claim.Status.VERIFIED:
        messages.error(request, "Only verified claimants can be paid.")
        return back_to_case(case)
    if claim.balance is not None and claim.balance <= 0:
        messages.error(request, f"{claim.full_name} has already received their full assessed amount.")
        return back_to_case(case)
    if case.stage != Case.Stage.READY:
        messages.error(request, "Move the case to 'Ready for payment' before recording payments.")
        return back_to_case(case)
    if case.is_lapsed:
        messages.error(request, "The expropriation has lapsed (Art. 36). Record an extension "
                                "agreement and its 5% payment first (Art. 37).")
        return back_to_case(case)
    destination = claim.payment_destination()
    if destination is None:
        messages.error(request, f"{claim.full_name} has no bank account yet. Record it, or wait "
                                "until 30 days after the request so payment can go to the public "
                                "treasury (Art. 38).")
        return back_to_case(case)

    form = PaymentForm(request.POST or None, claim=claim,
                       initial={"amount": claim.balance, "paid_on": timezone.localdate()})
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            # commit=False builds the object without saving, so we can fill the fields that are
            # not on the form (which claim, where the money goes) and then save().
            payment = form.save(commit=False)
            payment.claim = claim
            payment.destination = destination
            payment.save()
            balance = claim.balance
            log_event(case, "Payment recorded", request.user,
                      note=f"{claim.full_name}: {payment.amount:,.0f} RWF to "
                           f"{payment.get_destination_display().lower()}"
                           + (f"; balance {balance:,.0f} RWF" if balance is not None else ""))
        messages.success(request, f"Payment to {claim.full_name} recorded.")
        return redirect("cases:claim_receipt", pk=claim.pk)
    return render(request, "staff/payment_form.html",
                  {"form": form, "claim": claim, "case": case,
                   "destination": claim.payment_destination_label()})


# ---------------------------------------------------------------- staff: valuation


def get_report(case):
    # get_or_create returns the existing report, or creates it the first time.
    report, _ = ValuationReport.objects.get_or_create(case=case)
    return report


@staff_required
@require_POST
def valuation_report_update(request, reference):
    case = get_object_or_404(Case, reference=reference)
    form = ValuationReportForm(request.POST, instance=get_report(case))
    if not form.is_valid():
        show_form_errors(request, form)
        return back_to_case(case)
    report = form.save()
    log_event(case, "Valuation basis recorded", request.user,
              note=f"Valuer {report.valuer_name or '-'} (IRPV {report.valuer_irpv_number or '-'}), "
                   f"{report.get_price_edition_display() or 'reference prices not stated'}")
    messages.success(request, "Valuation basis saved.")
    return back_to_case(case)


@staff_required
@require_POST
def valuation_item_add(request, reference):
    case = get_object_or_404(Case, reference=reference)
    if case.payments_started:
        messages.error(request, "Payments have started, so the valuation can no longer change.")
        return back_to_case(case)
    form = ValuationItemForm(request.POST)
    if not form.is_valid():
        show_form_errors(request, form)
        return back_to_case(case)
    with transaction.atomic():
        report = get_report(case)
        item = form.save(commit=False)
        item.report = report
        item.save()
        report.update_case_total()
        log_event(case, f"Valuation item added: {item.get_category_display()}", request.user,
                  note=f"{item.description}: {item.amount:,.0f} RWF")
    messages.success(request, "Valuation item added.")
    return back_to_case(case)


@staff_required
@require_POST
def valuation_item_delete(request, pk):
    item = get_object_or_404(ValuationItem.objects.select_related("report__case"), pk=pk)
    case = item.report.case
    if case.payments_started:
        messages.error(request, "Payments have started, so the valuation can no longer change.")
        return back_to_case(case)
    with transaction.atomic():
        report = item.report
        item.delete()
        report.update_case_total()
        log_event(case, f"Valuation item removed: {item.get_category_display()}", request.user,
                  note=f"{item.description}: {item.amount:,.0f} RWF")
    messages.success(request, "Valuation item removed.")
    return back_to_case(case)


# ---------------------------------------------------------------- staff: receipts


@staff_required
def claim_receipt(request, pk):
    """Printable statement: assessed amount, every payment, and the balance still owed."""
    claim = get_object_or_404(Claim.objects.select_related("case__project", "case__parcel__location"),
                              pk=pk)
    case = claim.case
    return render(request, "staff/claim_receipt.html", {
        "claim": claim, "case": case,
        "items": getattr(getattr(case, "valuation_report", None), "items", ValuationItem.objects.none()).all(),
        "payments": claim.payments.all(),
        "today": timezone.localdate(),
    })


@staff_required
def documents_receipt(request, pk):
    """Printable list of the papers received from one claimant, with scan fingerprints."""
    claim = get_object_or_404(Claim.objects.select_related("case__project"), pk=pk)
    documents = list(claim.documents.select_related("received_by"))
    for document in documents:
        document.fingerprint_ok = document.scan_matches_fingerprint()
    return render(request, "staff/documents_receipt.html", {
        "claim": claim, "case": claim.case, "documents": documents,
        "today": timezone.localdate(),
    })
