import hashlib
import os
import uuid

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone

# Rwanda's 30 districts, grouped by province (Kigali, North, South, East, West).
DISTRICTS = [
    "Gasabo", "Kicukiro", "Nyarugenge",
    "Burera", "Gakenke", "Gicumbi", "Musanze", "Rulindo",
    "Gisagara", "Huye", "Kamonyi", "Muhanga", "Nyamagabe", "Nyanza", "Nyaruguru", "Ruhango",
    "Bugesera", "Gatsibo", "Kayonza", "Kirehe", "Ngoma", "Nyagatare", "Rwamagana",
    "Karongi", "Ngororero", "Nyabihu", "Nyamasheke", "Rubavu", "Rusizi", "Rutsiro",
]
DISTRICT_CHOICES = [(d, d) for d in DISTRICTS]

national_id_validator = RegexValidator(
    r"^\d{16}$", "A Rwandan national ID has exactly 16 digits."
)
upi_validator = RegexValidator(
    r"^\d+(/\d+){3,}$", "A UPI looks like 1/02/03/04/1234 (numbers separated by slashes)."
)


def make_reference(prefix, pk):
    """Readable unique reference, e.g. APP-2026-00042."""
    return f"{prefix}-{timezone.now().year}-{pk:05d}"


class LandUse(models.TextChoices):
    RESIDENTIAL = "residential", "Residential"
    AGRICULTURAL = "agricultural", "Agricultural"
    COMMERCIAL = "commercial", "Commercial"
    OTHER = "other", "Other"


class Location(models.Model):
    district = models.CharField(max_length=30, choices=DISTRICT_CHOICES)
    sector = models.CharField(max_length=60)

    class Meta:
        ordering = ["district", "sector"]
        constraints = [
            models.UniqueConstraint(fields=["district", "sector"], name="unique_location")
        ]

    def __str__(self):
        return f"{self.sector}, {self.district}"


class Owner(models.Model):
    national_id = models.CharField(
        max_length=16, unique=True, validators=[national_id_validator]
    )
    full_name = models.CharField(max_length=120)
    phone = models.CharField(max_length=20, blank=True)

    class Meta:
        ordering = ["full_name"]

    def __str__(self):
        return f"{self.full_name} ({self.national_id})"


class Parcel(models.Model):
    """A piece of land. Many-to-Many with Owner (joint ownership) through Ownership."""

    upi = models.CharField(
        "UPI", max_length=30, unique=True, validators=[upi_validator],
        help_text="Unique Parcel Identifier used by LAIS.",
    )
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="parcels")
    size_sqm = models.PositiveIntegerField("Size (m²)")
    land_use = models.CharField(max_length=20, choices=LandUse.choices)
    owners = models.ManyToManyField(Owner, through="Ownership", related_name="parcels")

    class Meta:
        ordering = ["upi"]

    def __str__(self):
        return self.upi


class Ownership(models.Model):
    parcel = models.ForeignKey(Parcel, on_delete=models.CASCADE, related_name="ownerships")
    owner = models.ForeignKey(Owner, on_delete=models.PROTECT, related_name="ownerships")
    share_percent = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(100)]
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["parcel", "owner"], name="unique_ownership")
        ]

    def __str__(self):
        return f"{self.owner.full_name}: {self.share_percent}% of {self.parcel.upi}"


class Application(models.Model):
    """A citizen's request to register land (the v1 feature)."""

    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Submitted"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    reference = models.CharField(max_length=20, unique=True, null=True, blank=True)
    full_name = models.CharField(max_length=120)
    national_id = models.CharField(max_length=16, validators=[national_id_validator])
    phone = models.CharField(max_length=20, blank=True)
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="applications")
    upi = models.CharField(
        "Parcel UPI", max_length=30, blank=True, validators=[upi_validator],
        help_text="The number on your parcel number confirmation sheet, for example 1/02/03/04/1234.",
    )
    size_sqm = models.PositiveIntegerField("Size (m²)")
    land_use = models.CharField(max_length=20, choices=LandUse.choices)
    is_married = models.BooleanField(
        "I am married", default=False,
        help_text="Married applicants also attach a civil status certificate and a notarized spouse agreement.",
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SUBMITTED)

    # The officer's checks before approval. Who ticked them, and when, is recorded.
    identity_checked = models.BooleanField(
        "Identity checked against the original ID", default=False)
    papers_checked = models.BooleanField(
        "Papers match the applicant, the UPI and the land", default=False)
    no_conflict_checked = models.BooleanField(
        "No one else (or the State) claims this parcel", default=False)
    checked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="checked_applications",
    )
    checked_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True)
    processed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="processed_applications",
    )
    processed_at = models.DateTimeField(null=True, blank=True)
    parcel = models.ForeignKey(
        Parcel, null=True, blank=True, on_delete=models.SET_NULL, related_name="applications"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.reference:
            self.reference = make_reference("APP", self.pk)
            super().save(update_fields=["reference"])

    def __str__(self):
        return self.reference or f"Application {self.pk}"

    CHECKS = ("identity_checked", "papers_checked", "no_conflict_checked")

    def required_documents(self):
        """Papers for first registration, as listed by Irembo / the National Land Authority."""
        D = ApplicationDocument.DocType
        papers = [D.CONFIRMATION_SHEET, D.CELL_COMMITTEE]
        if self.is_married:
            papers += [D.CIVIL_STATUS, D.SPOUSE_AGREEMENT]
        return papers

    def missing_documents(self):
        have = set(self.documents.values_list("doc_type", flat=True))
        return [d for d in self.required_documents() if d not in have]

    def checks(self):
        """(label, done) for each officer check, in order."""
        return [(self._meta.get_field(name).verbose_name, getattr(self, name)) for name in self.CHECKS]

    def approval_blockers(self):
        """Why this application cannot be approved yet. Empty means it can."""
        reasons = []
        labels = dict(ApplicationDocument.DocType.choices)
        reasons += [f"Missing paper: {labels[d]}" for d in self.missing_documents()]
        reasons += [f"Not checked yet: {label}" for label, done in self.checks() if not done]
        return reasons

    def warnings(self):
        """Signs of a duplicate or a conflict for the officer to look into (they do not block)."""
        notes = []
        others = Application.objects.filter(status=self.Status.SUBMITTED).exclude(pk=self.pk)
        if others.filter(national_id=self.national_id, location=self.location).exists():
            notes.append("The same person has another pending application in this sector.")
        if self.upi and others.filter(upi=self.upi).exists():
            notes.append(f"Another pending application gives the same UPI {self.upi}.")
        if self.upi and Parcel.objects.filter(upi=self.upi).exists():
            notes.append(f"UPI {self.upi} is already registered in LandTrack.")
        if Ownership.objects.filter(owner__national_id=self.national_id,
                                    parcel__location=self.location).exists():
            notes.append("The applicant already owns a registered parcel in this sector.")
        return notes


def sha256_of(file):
    """SHA-256 fingerprint of an uploaded or stored file."""
    digest = hashlib.sha256()
    for chunk in file.chunks() if hasattr(file, "chunks") else iter(lambda: file.read(65536), b""):
        digest.update(chunk)
    return digest.hexdigest()


def application_scan_path(document, filename):
    """Random file name, so no personal names end up in file paths."""
    ext = os.path.splitext(filename)[1].lower()
    return f"application_scans/{timezone.now():%Y/%m}/{uuid.uuid4().hex}{ext}"


class ApplicationDocument(models.Model):
    """A paper attached to a registration application. Stored privately; only staff can open it."""

    class DocType(models.TextChoices):
        CONFIRMATION_SHEET = "confirmation", "Parcel number confirmation sheet"
        CELL_COMMITTEE = "cell_committee", "Land ownership information document (cell land committee)"
        CIVIL_STATUS = "civil_status", "Civil status certificate (marriage record)"
        SPOUSE_AGREEMENT = "spouse_agreement", "Notarized spouse agreement"

    application = models.ForeignKey(Application, on_delete=models.CASCADE, related_name="documents")
    doc_type = models.CharField(max_length=20, choices=DocType.choices)
    scan = models.FileField(upload_to=application_scan_path)
    scan_sha256 = models.CharField("Scan fingerprint (SHA-256)", max_length=64)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+", help_text="Empty when the applicant uploaded it.",
    )

    class Meta:
        ordering = ["doc_type"]
        constraints = [models.UniqueConstraint(fields=["application", "doc_type"],
                                               name="one_paper_of_each_type")]

    def __str__(self):
        return f"{self.get_doc_type_display()} for {self.application}"

    @property
    def short_fingerprint(self):
        return self.scan_sha256[:12]

    def scan_matches_fingerprint(self):
        try:
            with self.scan.open("rb") as f:
                return sha256_of(f) == self.scan_sha256
        except (FileNotFoundError, ValueError):
            return False


@receiver(post_delete, sender=ApplicationDocument)
def delete_application_scan(sender, instance, **kwargs):
    if instance.scan:
        instance.scan.delete(save=False)
