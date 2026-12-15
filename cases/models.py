import os
import uuid
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone

from registry.models import DISTRICT_CHOICES, Parcel, make_reference, national_id_validator

# Law N° 32/2015 (expropriation in the public interest): compensation is due within
# 120 days of approval, and a 5% penalty applies if payment is late.
PAYMENT_DEADLINE_DAYS = 120
LATE_PENALTY_RATE = Decimal("0.05")
# Clock badge turns amber when this many days or fewer are left.
WARNING_DAYS = 30


class Project(models.Model):
    """A public project (road, school...) that needs land."""

    class Purpose(models.TextChoices):
        ROAD = "road", "Road"
        SCHOOL = "school", "School"
        ENERGY = "energy", "Energy"
        WATER = "water", "Water"
        OTHER = "other", "Other"

    name = models.CharField(max_length=150)
    project_owner = models.CharField(
        max_length=100, help_text='Who pays, e.g. "REG" or "City of Kigali".'
    )
    district = models.CharField(max_length=30, choices=DISTRICT_CHOICES)
    purpose = models.CharField(max_length=10, choices=Purpose.choices)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Case(models.Model):
    """Compensation for one parcel taken by one project. Runs the 120-day clock."""

    class Stage(models.TextChoices):
        VALUATION = "valuation", "Valuation"
        APPROVED = "approved", "Approved"
        VERIFICATION = "verification", "Verifying claimants"
        READY = "ready", "Ready for payment"
        PAID = "paid", "Paid"
        CLOSED = "closed", "Closed"

    reference = models.CharField(max_length=20, unique=True, null=True, blank=True)
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="cases")
    parcel = models.ForeignKey(Parcel, on_delete=models.PROTECT, related_name="cases")
    valuation_amount = models.DecimalField(
        "Valuation (RWF)", max_digits=14, decimal_places=0, null=True, blank=True
    )
    approved_on = models.DateField(
        null=True, blank=True, help_text="Date the district approved the valuation. Starts the clock."
    )
    stage = models.CharField(max_length=15, choices=Stage.choices, default=Stage.VALUATION)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["approved_on", "created_at"]
        constraints = [
            models.UniqueConstraint(fields=["project", "parcel"], name="unique_case_per_parcel")
        ]

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.reference:
            self.reference = make_reference("CMP", self.pk)
            super().save(update_fields=["reference"])

    def __str__(self):
        return self.reference or f"Case {self.pk}"

    @property
    def stage_index(self):
        return self.Stage.values.index(self.stage)

    # ---- 120-day clock -------------------------------------------------
    @property
    def deadline(self):
        if self.approved_on is None:
            return None
        return self.approved_on + timedelta(days=PAYMENT_DEADLINE_DAYS)

    @property
    def is_open(self):
        return self.stage not in (self.Stage.PAID, self.Stage.CLOSED)

    @property
    def days_left(self):
        """Days until the deadline (negative when overdue). None if the clock hasn't started."""
        if self.deadline is None:
            return None
        return (self.deadline - timezone.localdate()).days

    @property
    def is_overdue(self):
        return self.is_open and self.days_left is not None and self.days_left < 0

    @property
    def days_used(self):
        if self.days_left is None:
            return None
        return PAYMENT_DEADLINE_DAYS - self.days_left

    @property
    def clock_percent(self):
        """How much of the 120 days has passed, 0-100, for the ruler bar."""
        if self.days_used is None:
            return 0
        return max(0, min(100, round(self.days_used * 100 / PAYMENT_DEADLINE_DAYS)))

    @property
    def clock_colour(self):
        """Bootstrap colour for the clock badge."""
        if self.days_left is None or not self.is_open:
            return "secondary"
        if self.days_left < 0:
            return "danger"
        if self.days_left <= WARNING_DAYS:
            return "warning"
        return "success"

    @property
    def estimated_penalty(self):
        """Display-only estimate: 5% of the valuation once a case is overdue and unpaid."""
        if self.is_overdue and self.valuation_amount:
            return (self.valuation_amount * LATE_PENALTY_RATE).quantize(Decimal("1"))
        return None

    # ---- Hold rule ------------------------------------------------------
    def hold_reasons(self):
        """Plain-language reasons why payment cannot go ahead. Empty list = ready to pay."""
        claims = list(self.claims.exclude(status=Claim.Status.REJECTED))
        if not claims:
            return ["No claimants registered yet"]

        reasons = []
        pending = [c for c in claims if c.status == Claim.Status.PENDING]
        if pending:
            reasons.append(f"{len(pending)} claim{_s(pending)} not verified")

        missing = ClaimDocument.objects.filter(
            claim__in=claims, status=ClaimDocument.Status.MISSING
        ).count()
        if missing:
            reasons.append(f"{missing} document{'s' if missing != 1 else ''} missing")

        verified = [c for c in claims if c.status == Claim.Status.VERIFIED]
        no_bank = [c for c in verified if not c.bank_account]
        if no_bank:
            reasons.append(f"{len(no_bank)} verified claimant{_s(no_bank)} without bank details")

        if verified:
            total = sum(c.share_percent or 0 for c in verified)
            if total != 100:
                reasons.append(f"Shares of verified claimants add up to {total}%, not 100%")
        return reasons

    def hold_summary(self):
        reasons = self.hold_reasons()
        if not reasons:
            return ""
        return "On hold: " + ", ".join(reasons)

    def unpaid_verified_claims(self):
        return self.claims.filter(status=Claim.Status.VERIFIED, payment__isnull=True)

    def stage_change_error(self, new_stage):
        """Return a message explaining why the stage can't change, or None if it can."""
        if new_stage in (self.Stage.APPROVED, self.Stage.VERIFICATION, self.Stage.READY,
                         self.Stage.PAID) and self.approved_on is None:
            return "Set the approval date first (it starts the 120-day clock)."
        if new_stage == self.Stage.READY:
            reasons = self.hold_reasons()
            if reasons:
                return "Cannot mark ready for payment. " + self.hold_summary() + "."
        if new_stage == self.Stage.PAID:
            if not self.claims.filter(status=Claim.Status.VERIFIED).exists():
                return "Cannot mark paid: there are no verified claimants."
            unpaid = self.unpaid_verified_claims().count()
            if unpaid:
                return f"Cannot mark paid: {unpaid} verified claimant(s) have no payment recorded."
        return None


def _s(items):
    return "s" if len(items) != 1 else ""


class Claim(models.Model):
    """One person claiming compensation on a case. One case has many claims."""

    class Relationship(models.TextChoices):
        REGISTERED_OWNER = "owner", "Registered owner"
        SPOUSE = "spouse", "Spouse"
        CHILD = "child", "Child"
        SIBLING = "sibling", "Sibling"
        OTHER_HEIR = "heir", "Other heir"
        OTHER = "other", "Other"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        VERIFIED = "verified", "Verified"
        REJECTED = "rejected", "Rejected"

    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="claims")
    full_name = models.CharField(max_length=120)
    national_id = models.CharField(max_length=16, validators=[national_id_validator])
    relationship = models.CharField(max_length=10, choices=Relationship.choices)
    share_percent = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(100)],
        help_text="Leave empty until the family agrees on shares.",
    )
    bank_account = models.CharField(max_length=40, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["case", "national_id"], name="one_claim_per_person")
        ]

    def __str__(self):
        return f"{self.full_name} on {self.case}"

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        super().save(*args, **kwargs)
        if is_new:
            # A new claimant starts with their required papers all marked missing.
            ClaimDocument.objects.bulk_create(
                ClaimDocument(claim=self, doc_type=doc_type)
                for doc_type in self.required_documents()
            )

    def required_documents(self):
        """Which papers this claimant must bring depends on how they are related to the land."""
        D = ClaimDocument.DocType
        extra = {
            self.Relationship.REGISTERED_OWNER: [D.TITLE],
            self.Relationship.SPOUSE: [D.MARRIAGE],
            self.Relationship.CHILD: [D.SUCCESSION],
            self.Relationship.SIBLING: [D.SUCCESSION],
            self.Relationship.OTHER_HEIR: [D.SUCCESSION],
        }.get(self.relationship, [])
        return [D.NATIONAL_ID, *extra, D.BANK]

    @property
    def documents_complete(self):
        return not self.documents.filter(status=ClaimDocument.Status.MISSING).exists()


def scan_upload_path(document, filename):
    """Random file name, so no personal names end up in file paths."""
    ext = os.path.splitext(filename)[1].lower()
    return f"claim_scans/{timezone.now():%Y/%m}/{uuid.uuid4().hex}{ext}"


class ClaimDocument(models.Model):
    """One paper on a claimant's checklist, with an optional scanned copy."""

    class DocType(models.TextChoices):
        NATIONAL_ID = "id", "National ID copy"
        TITLE = "title", "Land title / UPI extract"
        SUCCESSION = "succession", "Succession document"
        MARRIAGE = "marriage", "Marriage certificate"
        BANK = "bank", "Bank details"

    class Status(models.TextChoices):
        MISSING = "missing", "Missing"
        RECEIVED = "received", "Received"

    claim = models.ForeignKey(Claim, on_delete=models.CASCADE, related_name="documents")
    doc_type = models.CharField(max_length=12, choices=DocType.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.MISSING)
    received_on = models.DateField(null=True, blank=True)
    scan = models.FileField(
        upload_to=scan_upload_path, blank=True,
        help_text="Scanned copy (PDF, JPG or PNG). Stored privately; only staff can open it.",
    )

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(fields=["claim", "doc_type"], name="one_document_per_type")
        ]

    def __str__(self):
        return f"{self.get_doc_type_display()} ({self.get_status_display()})"


@receiver(post_delete, sender=ClaimDocument)
def delete_scan_file(sender, instance, **kwargs):
    """When a document row is deleted (also when its claim or case is), delete its file too."""
    if instance.scan:
        instance.scan.delete(save=False)


class Payment(models.Model):
    """The payment made to one claimant. One-to-One with Claim."""

    claim = models.OneToOneField(Claim, on_delete=models.CASCADE, related_name="payment")
    amount = models.DecimalField("Amount (RWF)", max_digits=14, decimal_places=0)
    paid_on = models.DateField()
    reference = models.CharField("Bank reference", max_length=40)

    def __str__(self):
        return f"{self.amount} RWF to {self.claim.full_name}"


class CaseEvent(models.Model):
    """One line on a case's timeline."""

    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="events")
    action = models.CharField(max_length=200)
    note = models.TextField(blank=True)
    done_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["created_at", "pk"]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d} {self.action}"


def log_event(case, action, user=None, note=""):
    return CaseEvent.objects.create(case=case, action=action, done_by=user, note=note)
