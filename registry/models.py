from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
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
    size_sqm = models.PositiveIntegerField("Size (m²)")
    land_use = models.CharField(max_length=20, choices=LandUse.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SUBMITTED)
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
