"""
Models of the "registry" app: the land register (version 1 of LandTrack).

The three relationship types from the course are all here:
  - One-to-Many:  Location -> Parcels      (ForeignKey on Parcel)
  - Many-to-Many: Parcel <-> Owner         (ManyToManyField with an extra table, Ownership,
                                            that also stores each owner's share %)
  - One-to-Many:  Application -> Documents (ForeignKey on ApplicationDocument)
"""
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
# choices need (value saved in the database, label shown to people) pairs.
DISTRICT_CHOICES = [(d, d) for d in DISTRICTS]

# A validator checks a value before it is saved. RegexValidator compares it with a pattern:
# ^\d{16}$ means "exactly 16 digits, nothing else".
national_id_validator = RegexValidator(
    r"^\d{16}$", "A Rwandan national ID has exactly 16 digits."
)
upi_validator = RegexValidator(
    r"^\d+(/\d+){3,}$", "A UPI looks like 1/02/03/04/1234 (numbers separated by slashes)."
)


# Used after a record is saved for the first time, because only then does it have a pk (id).
def make_reference(prefix, pk):
    """Readable unique reference, e.g. APP-2026-00042."""
    return f"{prefix}-{timezone.now().year}-{pk:05d}"


# TextChoices is a short way to write a list of choices for a CharField.
# In code we write LandUse.RESIDENTIAL; the database stores "residential".
class LandUse(models.TextChoices):
    RESIDENTIAL = "residential", "Residential"
    AGRICULTURAL = "agricultural", "Agricultural"
    COMMERCIAL = "commercial", "Commercial"
    OTHER = "other", "Other"


# One location (a sector inside a district) has many parcels: see Parcel.location below.
# All 416 sectors are loaded by the migration 0002_load_rwanda_sectors.
class Location(models.Model):
    district = models.CharField(max_length=30, choices=DISTRICT_CHOICES)
    sector = models.CharField(max_length=60)

    class Meta:
        # Meta holds options about the table. ordering = the default sort order of lists.
        ordering = ["district", "sector"]
        # The database refuses a second row with the same district AND sector.
        constraints = [
            models.UniqueConstraint(fields=["district", "sector"], name="unique_location")
        ]

    # __str__ is the text Django shows for this object, e.g. in dropdowns and the admin.
    def __str__(self):
        return f"{self.sector}, {self.district}"


# A registered land owner. unique=True on national_id: one person, one Owner row.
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
    # ONE-TO-MANY: the ForeignKey goes on the "many" side. Each parcel stores one location_id.
    # on_delete=PROTECT: a location that still has parcels cannot be deleted.
    # related_name="parcels" lets us write location.parcels.all() (reverse access).
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="parcels")
    size_sqm = models.PositiveIntegerField("Size (m²)")
    land_use = models.CharField(max_length=20, choices=LandUse.choices)
    # MANY-TO-MANY: a parcel can have many owners and an owner can have many parcels.
    # through="Ownership" uses our own link table (below) so we can store the share % on each link.
    # Reverse: owner.parcels.all()
    owners = models.ManyToManyField(Owner, through="Ownership", related_name="parcels")

    class Meta:
        ordering = ["upi"]

    def __str__(self):
        return self.upi


# The link table of the many-to-many above: one row = "this owner holds X% of this parcel".
# The shares of one parcel must add up to 100% (checked in forms.OwnershipFormSet).
class Ownership(models.Model):
    # CASCADE: deleting a parcel also deletes its ownership rows.
    # PROTECT on owner: an owner who still holds a parcel cannot be deleted.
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


# A citizen's request to register land. It starts as "submitted"; an officer approves or rejects it.
class Application(models.Model):
    """A citizen's request to register land (the v1 feature)."""

    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Submitted"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    # null=True because the reference is only known after the first save (see save() below).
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
    # A ForeignKey to Django's built-in User (the officer). SET_NULL: if that user account is
    # deleted, the application stays and this field becomes empty.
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
    # auto_now_add=True fills the date automatically when the row is first saved.
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        # The minus sign means newest first.
        ordering = ["-created_at"]

    # We override save(): first save normally (this gives the row its pk),
    # then, the first time only, build the reference from that pk and save that one field.
    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.reference:
            self.reference = make_reference("APP", self.pk)
            super().save(update_fields=["reference"])

    def __str__(self):
        return self.reference or f"Application {self.pk}"

    # The methods below are the "rules" of an application. Views and templates call them,
    # so the rules live in one place.
    CHECKS = ("identity_checked", "papers_checked", "no_conflict_checked")

    def required_documents(self):
        """Papers for first registration, as listed by Irembo / the National Land Authority."""
        D = ApplicationDocument.DocType
        papers = [D.CONFIRMATION_SHEET, D.CELL_COMMITTEE]
        if self.is_married:
            papers += [D.CIVIL_STATUS, D.SPOUSE_AGREEMENT]
        return papers

    # self.documents is the reverse side of ApplicationDocument.application (related_name="documents").
    # values_list(..., flat=True) gives a plain list of doc_type values.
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


# A SHA-256 "fingerprint" is a 64-character code calculated from a file's bytes.
# If even one byte of the file changes later, the code changes, so we can prove a scan was not swapped.
# We read the file in pieces (chunks) so a big file does not fill the memory.
def sha256_of(file):
    """SHA-256 fingerprint of an uploaded or stored file."""
    digest = hashlib.sha256()
    for chunk in file.chunks() if hasattr(file, "chunks") else iter(lambda: file.read(65536), b""):
        digest.update(chunk)
    return digest.hexdigest()


# upload_to can be a function: Django calls it to choose where an uploaded file is saved.
# uuid4().hex is a random name, so file names never contain people's names.
def application_scan_path(document, filename):
    """Random file name, so no personal names end up in file paths."""
    ext = os.path.splitext(filename)[1].lower()
    return f"application_scans/{timezone.now():%Y/%m}/{uuid.uuid4().hex}{ext}"


# ONE-TO-MANY: one application has many papers (application.documents.all()).
class ApplicationDocument(models.Model):
    """A paper attached to a registration application. Stored privately; only staff can open it."""

    class DocType(models.TextChoices):
        CONFIRMATION_SHEET = "confirmation", "Parcel number confirmation sheet"
        CELL_COMMITTEE = "cell_committee", "Land ownership information document (cell land committee)"
        CIVIL_STATUS = "civil_status", "Civil status certificate (marriage record)"
        SPOUSE_AGREEMENT = "spouse_agreement", "Notarized spouse agreement"

    application = models.ForeignKey(Application, on_delete=models.CASCADE, related_name="documents")
    doc_type = models.CharField(max_length=20, choices=DocType.choices)
    # FileField saves the file on disk (in MEDIA_ROOT = private_media/) and keeps only its path in the database.
    scan = models.FileField(upload_to=application_scan_path)
    scan_sha256 = models.CharField("Scan fingerprint (SHA-256)", max_length=64)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+", help_text="Empty when the applicant uploaded it.",
    )

    class Meta:
        ordering = ["doc_type"]
        # At most one paper of each type per application (a new upload replaces the old one in the view).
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


# A signal: Django calls this function automatically after an ApplicationDocument row is deleted.
# Deleting the row does not delete the file on disk by itself, so we do it here.
@receiver(post_delete, sender=ApplicationDocument)
def delete_application_scan(sender, instance, **kwargs):
    if instance.scan:
        instance.scan.delete(save=False)
