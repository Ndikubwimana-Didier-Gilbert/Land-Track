"""
Models of the "cases" app: compensation when the government takes land (expropriation).

How the tables are linked (the three relationship types from the course):
  - One-to-Many:  Project -> Cases, Parcel -> Cases, Case -> Claims, Case -> Events,
                  Claim -> Documents, Claim -> Payments, ValuationReport -> Items
  - One-to-One:   Case <-> ValuationReport (each case has exactly one valuation report)
  - Many-to-Many: Parcel <-> Owner, in registry/models.py

Most rules of Law N° 32/2015 are written as methods and @property values on Case and
Claim, so the views and templates only ask questions like case.days_left or
case.hold_reasons() and never repeat the rules.
"""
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

from registry.models import (
    DISTRICT_CHOICES, Parcel, make_reference, national_id_validator, sha256_of,
)

# Law N° 32/2015 of 11/06/2015 relating to expropriation in the public interest.
# Article numbers refer to the English text in the Official Gazette n° 35 of 31/08/2015.
PAYMENT_DEADLINE_DAYS = 120       # Art. 36: pay within 120 days of approval
RELOCATION_DAYS = 120             # Art. 36: owner relocates within 120 days after payment
MAX_EXTENSION_DAYS = 365          # Art. 37: an agreed extension cannot exceed one year
ACCOUNT_DEADLINE_DAYS = 30        # Art. 38: no account within 30 days -> public treasury
DISTURBANCE_RATE = Decimal("0.05")  # Art. 28: disturbance allowance, 5% of the property value
DELAY_RATE = Decimal("0.05")        # Art. 37: 5% of fair compensation for delay or retraction
# Clock badge turns amber when this many days or fewer are left.
WARNING_DAYS = 30


# Money uses Decimal, not float, so amounts are exact (0.1 + 0.2 is not exactly 0.3 with floats).
# quantize(Decimal("1")) rounds to whole francs.
def five_percent(amount):
    return (amount * DELAY_RATE).quantize(Decimal("1"))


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


# Not a model (no table): just names for the possible legal situations of a case.
class LegalStatus:
    """Where a case stands under Articles 36 and 37. Computed, never stored."""

    NOT_STARTED = "not_started"
    ON_TIME = "on_time"
    EXTENSION_UNPAID = "extension_unpaid"
    EXTENDED = "extended"
    LAPSED = "lapsed"
    PAID_ON_TIME = "paid_on_time"
    PAID_LATE = "paid_late"
    RETRACTED = "retracted"
    CLOSED = "closed"

    LABELS = {
        NOT_STARTED: "Clock not started",
        ON_TIME: "Within the 120 days",
        EXTENSION_UNPAID: "Extension agreed, 5% not yet paid",
        EXTENDED: "Within the agreed extension",
        LAPSED: "Lapsed: null and void",
        PAID_ON_TIME: "Paid on time",
        PAID_LATE: "Paid late",
        RETRACTED: "Retracted by the expropriator",
        CLOSED: "Closed",
    }
    COLOURS = {
        NOT_STARTED: "secondary", ON_TIME: "success", EXTENSION_UNPAID: "danger",
        EXTENDED: "warning", LAPSED: "danger", PAID_ON_TIME: "success", PAID_LATE: "warning",
        RETRACTED: "dark", CLOSED: "secondary",
    }


class Case(models.Model):
    """Compensation for one parcel taken by one project. Runs the 120-day clock."""

    class Stage(models.TextChoices):
        VALUATION = "valuation", "Valuation"
        APPROVED = "approved", "Approved"
        VERIFICATION = "verification", "Verifying claimants"
        READY = "ready", "Ready for payment"
        PAID = "paid", "Paid"
        CLOSED = "closed", "Closed"
        RETRACTED = "retracted", "Retracted"

    # A case in one of these stages needs no more work and is not counted as open.
    FINISHED_STAGES = (Stage.PAID, Stage.CLOSED, Stage.RETRACTED)

    reference = models.CharField(max_length=20, unique=True, null=True, blank=True)
    # ONE-TO-MANY: one project (for example a road) affects many parcels, so it has many cases.
    # project.cases.all() lists them. PROTECT: a project with cases cannot be deleted.
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="cases")
    parcel = models.ForeignKey(Parcel, on_delete=models.PROTECT, related_name="cases")
    valuation_amount = models.DecimalField(
        "Value of land and assets (RWF)", max_digits=14, decimal_places=0, null=True, blank=True,
        help_text="Land, crops and buildings. Calculated from the valuation items once you add them. "
                  "The 5% disturbance allowance (Art. 28) is added automatically.",
    )
    report_approved_on = models.DateField(
        "Valuation report approved by the expropriator on", null=True, blank=True,
        help_text="Art. 31. Owners then have 7 days to object (Art. 33).",
    )
    approved_on = models.DateField(
        "Approved by the District/City of Kigali Council or Ministry on", null=True, blank=True,
        help_text="Art. 36. This date starts the 120-day payment clock.",
    )
    stage = models.CharField(max_length=15, choices=Stage.choices, default=Stage.VALUATION)
    works_started_on = models.DateField(
        "Works started on the land on", null=True, blank=True,
        help_text="Art. 35: owners must be paid before they relocate.",
    )

    # Art. 37: agreed extension after the 120 days.
    extension_agreed_on = models.DateField("Extension agreed on", null=True, blank=True)
    extension_until = models.DateField(
        "Extended deadline", null=True, blank=True,
        help_text="At most one year after the 120 days end (Art. 37).",
    )
    extension_penalty_paid_on = models.DateField(
        "5% delay compensation paid on", null=True, blank=True,
        help_text="Art. 37: must be paid before the extension can start.",
    )
    retracted_on = models.DateField("Retracted on", null=True, blank=True)

    # Art. 38: where the money goes when an owner's own account can't be used.
    co_owner_dispute = models.BooleanField(
        "Co-owners are in dispute", default=False,
        help_text="Art. 38: compensation goes to the public treasury until the dispute is resolved.",
    )
    joint_account = models.CharField(
        "Agreed joint account", max_length=60, blank=True,
        help_text="Art. 38: co-owners who agree may name one joint account (written authorisation needed).",
    )
    mortgage_bank = models.CharField(
        "Mortgaged to (bank)", max_length=80, blank=True,
        help_text="Art. 38: compensation goes to the account the bank designates.",
    )
    abandoned = models.BooleanField(
        "Property is abandoned", default=False,
        help_text="Art. 38: compensation goes to a blocked account.",
    )
    accounts_requested_on = models.DateField(
        "Claimants asked for bank accounts on", null=True, blank=True,
        help_text="Art. 38: if no account is given within 30 days, payment goes to the public treasury.",
    )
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

    # @property turns a method into a value we read without brackets: case.fair_compensation,
    # not case.fair_compensation(). Nothing below is stored; it is calculated each time from the saved fields.
    @property
    def stage_index(self):
        return self.Stage.values.index(self.stage)

    # ---- Money (Art. 27, 28, 37) ----------------------------------------
    @property
    def disturbance_allowance(self):
        if not self.valuation_amount:
            return None
        return (self.valuation_amount * DISTURBANCE_RATE).quantize(Decimal("1"))

    @property
    def fair_compensation(self):
        """Value of land and assets plus the 5% disturbance allowance."""
        if not self.valuation_amount:
            return None
        return self.valuation_amount + self.disturbance_allowance

    @property
    def five_percent_of_fair_compensation(self):
        return five_percent(self.fair_compensation) if self.fair_compensation else None

    @property
    def delay_compensation_due(self):
        """5% of fair compensation owed under Art. 37, or None if nothing is owed."""
        if not self.fair_compensation or not self.approved_on:
            return None
        status = self.legal_status
        if status == LegalStatus.RETRACTED:
            # Retraction after an agreed extension owes a second 5% (Art. 37).
            times = 2 if self.extension_agreed_on else 1
            return five_percent(self.fair_compensation) * times
        if status in (LegalStatus.LAPSED, LegalStatus.PAID_LATE, LegalStatus.EXTENSION_UNPAID,
                      LegalStatus.EXTENDED):
            return five_percent(self.fair_compensation)
        return None

    # ---- 120-day clock (Art. 36, 37) ------------------------------------
    @property
    def deadline(self):
        if self.approved_on is None:
            return None
        return self.approved_on + timedelta(days=PAYMENT_DEADLINE_DAYS)

    @property
    def latest_extension_date(self):
        if self.deadline is None:
            return None
        return self.deadline + timedelta(days=MAX_EXTENSION_DAYS)

    @property
    def extension_in_force(self):
        """An extension counts only once agreed, dated and its 5% paid (Art. 37)."""
        return bool(self.extension_agreed_on and self.extension_until
                    and self.extension_penalty_paid_on)

    @property
    def effective_deadline(self):
        if self.extension_in_force:
            return self.extension_until
        return self.deadline

    @property
    def is_open(self):
        return self.stage not in self.FINISHED_STAGES

    @property
    def days_left(self):
        """Days until the (possibly extended) deadline; negative once passed."""
        if self.effective_deadline is None:
            return None
        return (self.effective_deadline - timezone.localdate()).days

    @property
    def is_lapsed(self):
        """Art. 36: unpaid past the deadline, with no extension in force."""
        return self.is_open and self.days_left is not None and self.days_left < 0

    # Kept for the dashboard sorting and older templates.
    is_overdue = is_lapsed

    @property
    def last_payment_date(self):
        return Payment.objects.filter(claim__case=self).aggregate(
            last=models.Max("paid_on"))["last"]

    @property
    def legal_status(self):
        if self.stage == self.Stage.RETRACTED:
            return LegalStatus.RETRACTED
        if self.approved_on is None:
            return LegalStatus.CLOSED if self.stage == self.Stage.CLOSED else LegalStatus.NOT_STARTED
        if self.stage in (self.Stage.PAID, self.Stage.CLOSED):
            last = self.last_payment_date
            if last is None:
                return LegalStatus.CLOSED
            return LegalStatus.PAID_ON_TIME if last <= self.effective_deadline else LegalStatus.PAID_LATE
        today = timezone.localdate()
        if today <= self.deadline:
            return LegalStatus.ON_TIME
        if self.extension_agreed_on and not self.extension_penalty_paid_on:
            return LegalStatus.EXTENSION_UNPAID
        if self.extension_in_force and today <= self.extension_until:
            return LegalStatus.EXTENDED
        return LegalStatus.LAPSED

    @property
    def legal_status_label(self):
        return LegalStatus.LABELS[self.legal_status]

    @property
    def legal_status_colour(self):
        return LegalStatus.COLOURS[self.legal_status]

    @property
    def clock_total_days(self):
        if self.extension_in_force:
            return (self.extension_until - self.approved_on).days
        return PAYMENT_DEADLINE_DAYS

    @property
    def days_used(self):
        if self.days_left is None:
            return None
        return self.clock_total_days - self.days_left

    @property
    def clock_percent(self):
        """How much of the payment period has passed, 0-100, for the ruler bar."""
        if self.days_used is None:
            return 0
        return max(0, min(100, round(self.days_used * 100 / self.clock_total_days)))

    @property
    def clock_colour(self):
        """Bootstrap colour for the clock badge."""
        if self.days_left is None or not self.is_open:
            return "secondary"
        if self.days_left < 0:
            return "danger"
        if self.days_left <= WARNING_DAYS or self.extension_in_force:
            return "warning"
        return "success"

    # ---- After payment (Art. 35, 36) ------------------------------------
    @property
    def relocation_deadline(self):
        """Owners have 120 days after payment to relocate (Art. 36)."""
        if self.stage not in (self.Stage.PAID, self.Stage.CLOSED):
            return None
        last = self.last_payment_date
        return last + timedelta(days=RELOCATION_DAYS) if last else None

    @property
    def works_before_payment(self):
        """Art. 35: compensation must be paid before relocation. True if works started first."""
        if not self.works_started_on:
            return False
        last = self.last_payment_date
        fully_paid = self.stage in (self.Stage.PAID, self.Stage.CLOSED)
        return not fully_paid or (last is not None and self.works_started_on < last)

    # ---- Art. 38 payment destination ------------------------------------
    @property
    def account_deadline(self):
        if not self.accounts_requested_on:
            return None
        return self.accounts_requested_on + timedelta(days=ACCOUNT_DEADLINE_DAYS)

    @property
    def case_wide_destination(self):
        """A destination that applies to every claimant, or None if each uses their own."""
        if self.co_owner_dispute:
            return Payment.Destination.TREASURY_DISPUTE
        if self.mortgage_bank:
            return Payment.Destination.MORTGAGE_BANK
        if self.abandoned:
            return Payment.Destination.BLOCKED_ACCOUNT
        if self.joint_account:
            return Payment.Destination.JOINT_ACCOUNT
        return None

    # ---- Hold rule ------------------------------------------------------
    # THE HOLD FLAG: the main idea of LandTrack. Each rule below that is not met adds one sentence
    # to the list. The case page, the public tracker and the dashboard all show this same list.
    def hold_reasons(self):
        """Plain-language reasons why payment cannot go ahead. Empty list = ready to pay.

        Bank accounts and family disagreements are NOT reasons to stop: Art. 38 says where
        the money goes instead (treasury, joint account, bank or blocked account).
        """
        reasons = []
        if self.extension_agreed_on and not self.extension_penalty_paid_on:
            reasons.append("The 5% delay compensation for the extension is not paid (Art. 37)")

        claims = list(self.claims.exclude(status=Claim.Status.REJECTED))
        if not claims:
            return ["No claimants registered yet"] + reasons

        pending = [c for c in claims if c.status == Claim.Status.PENDING]
        if pending:
            reasons.append(f"{len(pending)} claim{_s(pending)} not verified")

        missing = ClaimDocument.objects.filter(
            claim__in=claims, status=ClaimDocument.Status.MISSING
        ).count()
        if missing:
            reasons.append(f"{missing} document{'s' if missing != 1 else ''} missing")

        verified = [c for c in claims if c.status == Claim.Status.VERIFIED]
        waiting = [c for c in verified if c.payment_destination() is None]
        if waiting:
            if self.accounts_requested_on:
                left = (self.account_deadline - timezone.localdate()).days
                reasons.append(f"{len(waiting)} verified claimant{_s(waiting)} without a bank "
                               f"account ({left} day{'s' if left != 1 else ''} left before the "
                               f"public treasury, Art. 38)")
            else:
                reasons.append(f"{len(waiting)} verified claimant{_s(waiting)} without a bank "
                               f"account: record the date they were asked (Art. 38)")

        if verified and not self.co_owner_dispute:
            total = sum(c.share_percent or 0 for c in verified)
            if total != 100:
                reasons.append(f"Shares of verified claimants add up to {total}%, not 100%. "
                               f"If the co-owners disagree, mark them as in dispute (Art. 38)")

        return reasons

    def hold_summary(self):
        reasons = self.hold_reasons()
        if not reasons:
            return ""
        return "On hold: " + ", ".join(reasons)

    def unpaid_verified_claims(self):
        """Verified claimants who have no payment yet, or still have a balance to receive."""
        return [c for c in self.claims.filter(status=Claim.Status.VERIFIED) if not c.fully_paid]

    @property
    def payments_started(self):
        return Payment.objects.filter(claim__case=self).exists()

    @property
    def total_paid(self):
        return Payment.objects.filter(claim__case=self).aggregate(
            total=models.Sum("amount"))["total"] or Decimal("0")

    @property
    def balance(self):
        if not self.fair_compensation:
            return None
        return self.fair_compensation - self.total_paid

    # Called by the view before changing the stage. Returning a message blocks the change;
    # returning None allows it. This is how the app refuses steps the law does not allow.
    def stage_change_error(self, new_stage):
        """Return a message explaining why the stage can't change, or None if it can."""
        if new_stage in (self.Stage.APPROVED, self.Stage.VERIFICATION, self.Stage.READY,
                         self.Stage.PAID) and self.approved_on is None:
            return "Set the council or ministry approval date first (it starts the 120-day clock)."
        if new_stage in (self.Stage.READY, self.Stage.PAID) and self.is_lapsed:
            return ("The 120-day deadline has passed with no extension in force, so the "
                    "expropriation is null and void (Art. 36). Record an extension agreement and "
                    "its 5% payment (Art. 37), or retract or close the case.")
        if new_stage == self.Stage.READY:
            reasons = self.hold_reasons()
            if reasons:
                return "Cannot mark ready for payment. " + self.hold_summary() + "."
        if new_stage == self.Stage.PAID:
            if not self.claims.filter(status=Claim.Status.VERIFIED).exists():
                return "Cannot mark paid: there are no verified claimants."
            unpaid = len(self.unpaid_verified_claims())
            if unpaid:
                return (f"Cannot mark paid: {unpaid} verified claimant(s) have not received "
                        f"their full assessed amount.")
            if self.balance is not None and self.balance > 0:
                return f"Cannot mark paid: {self.balance:,.0f} RWF of the fair compensation is still unpaid."
        if new_stage == self.Stage.RETRACTED and not self.is_open:
            return "Only an open case can be retracted."
        return None


class ValuationReport(models.Model):
    """The valuer's report for a case. One-to-One with Case (Art. 29-31)."""

    class PriceEdition(models.TextChoices):
        Y2018 = "2018", "2018 reference prices (Official Gazette)"
        Y2021 = "2021", "2021 reference prices"
        NEWER = "newer", "Newer edition"
        MARKET = "market", "Market evidence only"

    # ONE-TO-ONE: each case has exactly one valuation report (like User <-> Profile in the class project).
    # case.valuation_report gives the report; report.case gives the case.
    case = models.OneToOneField(Case, on_delete=models.CASCADE, related_name="valuation_report")
    valuer_name = models.CharField(max_length=120, blank=True)
    valuer_irpv_number = models.CharField(
        "Valuer's IRPV registration number", max_length=30, blank=True,
        help_text="Valuers must be certified by the Institute of Real Property Valuers (Art. 22).",
    )
    price_edition = models.CharField(
        "Reference prices used", max_length=10, choices=PriceEdition.choices, blank=True,
    )
    report_date = models.DateField(null=True, blank=True)

    def __str__(self):
        return f"Valuation report for {self.case}"

    @property
    def total(self):
        return self.items.aggregate(total=models.Sum("amount"))["total"] or Decimal("0")

    def update_case_total(self):
        """Keep Case.valuation_amount equal to the sum of the line items."""
        self.case.valuation_amount = self.total if self.items.exists() else None
        self.case.save(update_fields=["valuation_amount"])


class ValuationItem(models.Model):
    """One line of the valuation: what is on the land and what it is worth (Art. 27)."""

    class Category(models.TextChoices):
        LAND = "land", "Land"
        BUILDING = "building", "Building or structure"
        CROPS = "crops", "Crops"
        TREES = "trees", "Trees"
        OTHER = "other", "Other"

    # ONE-TO-MANY: one report has many lines (land, house, trees...). report.items.all()
    report = models.ForeignKey(ValuationReport, on_delete=models.CASCADE, related_name="items")
    category = models.CharField(max_length=10, choices=Category.choices)
    description = models.CharField(max_length=200, help_text='For example "Brick house, 3 rooms" or "40 avocado trees".')
    amount = models.DecimalField("Value (RWF)", max_digits=14, decimal_places=0,
                                 validators=[MinValueValidator(1)])

    class Meta:
        ordering = ["category", "pk"]

    def __str__(self):
        return f"{self.get_category_display()}: {self.description}"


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

    # ONE-TO-MANY: one case has many claimants (owners, spouse, children...). case.claims.all()
    # CASCADE: deleting a case deletes its claims too.
    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="claims")
    full_name = models.CharField(max_length=120)
    national_id = models.CharField(max_length=16, validators=[national_id_validator])
    relationship = models.CharField(max_length=10, choices=Relationship.choices)
    share_percent = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(100)],
        help_text="Leave empty until the family agrees on shares.",
    )
    is_married = models.BooleanField(
        "Married", default=False,
        help_text="Art. 26: married owners must show a civil status certificate and their matrimonial regime.",
    )
    bank_account = models.CharField(max_length=40, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    rejection_reason = models.TextField(
        blank=True, help_text="Required when a claim is rejected. The claimant sees it on the tracker.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["case", "national_id"], name="one_claim_per_person")
        ]

    def __str__(self):
        return f"{self.full_name} on {self.case}"

    # After saving a claim, make sure its paper checklist matches its relationship and marriage.
    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self.sync_required_documents()

    # The paper checklist depends on who the claimant is. The home page "Papers to bring"
    # table is built from this same method, so the two always agree.
    def required_documents(self):
        """Which papers this claimant must bring (Art. 26 and the succession rules)."""
        D = ClaimDocument.DocType
        papers = [D.NATIONAL_ID]
        if self.relationship == self.Relationship.REGISTERED_OWNER:
            papers.append(D.TITLE)
        if self.relationship in (self.Relationship.CHILD, self.Relationship.SIBLING,
                                 self.Relationship.OTHER_HEIR):
            papers.append(D.SUCCESSION)
        if self.relationship == self.Relationship.OTHER:
            papers.append(D.PROOF_OF_RIGHT)
        if self.is_married or self.relationship == self.Relationship.SPOUSE:
            papers += [D.CIVIL_STATUS, D.MATRIMONIAL_REGIME]
        return papers

    def sync_required_documents(self):
        """Match the checklist to the papers this claimant needs.

        Adds any required paper that is missing from the list. Removes a paper that is no
        longer required (for example "Married" was unticked) only while it is still empty:
        a paper that was received or has a scan stays, so no record of it is lost.
        """
        required = self.required_documents()
        have = set(self.documents.values_list("doc_type", flat=True))
        ClaimDocument.objects.bulk_create(
            ClaimDocument(claim=self, doc_type=doc_type)
            for doc_type in required if doc_type not in have
        )
        self.documents.exclude(doc_type__in=required).filter(
            status=ClaimDocument.Status.MISSING, scan="",
        ).delete()

    # ---- What this claimant is owed and has received --------------------
    @property
    def assessed_amount(self):
        """Their share of fair compensation, or None until the share and valuation are known."""
        fair = self.case.fair_compensation
        if not fair or not self.share_percent:
            return None
        return (fair * self.share_percent / 100).quantize(Decimal("1"))

    @property
    def paid_total(self):
        return self.payments.aggregate(total=models.Sum("amount"))["total"] or Decimal("0")

    @property
    def balance(self):
        if self.assessed_amount is None:
            return None
        return self.assessed_amount - self.paid_total

    @property
    def fully_paid(self):
        """Fully paid = balance is zero. Without a known share, at least one payment is needed."""
        if self.balance is None:
            return self.payments.exists()
        return self.balance <= 0

    def payment_destination(self):
        """Where this claimant's compensation must be paid under Art. 38.

        Returns a Payment.Destination value, or None while we are still waiting for an account.
        """
        case_wide = self.case.case_wide_destination
        if case_wide:
            return case_wide
        if self.bank_account:
            return Payment.Destination.OWN_ACCOUNT
        deadline = self.case.account_deadline
        if deadline and timezone.localdate() > deadline:
            return Payment.Destination.TREASURY_NO_ACCOUNT
        return None

    def payment_destination_label(self):
        destination = self.payment_destination()
        if destination is None:
            return "Waiting for a bank account"
        label = Payment.Destination(destination).label
        if destination == Payment.Destination.OWN_ACCOUNT:
            return f"{label} ({self.bank_account})"
        if destination == Payment.Destination.JOINT_ACCOUNT:
            return f"{label} ({self.case.joint_account})"
        if destination == Payment.Destination.MORTGAGE_BANK:
            return f"{label} ({self.case.mortgage_bank})"
        return label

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
        CIVIL_STATUS = "civil_status", "Civil status certificate"
        MATRIMONIAL_REGIME = "regime", "Proof of matrimonial regime"
        PROOF_OF_RIGHT = "proof_right", "Proof of right (sale contract or local leader's attestation)"

    class Status(models.TextChoices):
        MISSING = "missing", "Missing"
        RECEIVED = "received", "Received"

    # ONE-TO-MANY: one claimant has many papers. claim.documents.all()
    claim = models.ForeignKey(Claim, on_delete=models.CASCADE, related_name="documents")
    doc_type = models.CharField(max_length=12, choices=DocType.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.MISSING)
    received_on = models.DateField(null=True, blank=True)
    scan = models.FileField(
        upload_to=scan_upload_path, blank=True,
        help_text="Scanned copy (PDF, JPG or PNG). Stored privately; only staff can open it.",
    )
    scan_sha256 = models.CharField("Scan fingerprint (SHA-256)", max_length=64, blank=True)
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="received_documents",
    )

    @property
    def short_fingerprint(self):
        return self.scan_sha256[:12] if self.scan_sha256 else ""

    def scan_matches_fingerprint(self):
        """Recompute the file's hash: True if unchanged, False if changed, None if no scan."""
        if not self.scan or not self.scan_sha256:
            return None
        with self.scan.open("rb") as f:
            return sha256_of(f) == self.scan_sha256

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(fields=["claim", "doc_type"], name="one_document_per_type")
        ]

    def __str__(self):
        return f"{self.get_doc_type_display()} ({self.get_status_display()})"


# Signal: runs automatically after a ClaimDocument is deleted, to delete its file from the disk too.
@receiver(post_delete, sender=ClaimDocument)
def delete_scan_file(sender, instance, **kwargs):
    """When a document row is deleted (also when its claim or case is), delete its file too."""
    if instance.scan:
        instance.scan.delete(save=False)


class Payment(models.Model):
    """One payment to a claimant. A claimant can receive several (for example a balance later)."""

    class Destination(models.TextChoices):
        # Art. 38 of Law N° 32/2015.
        OWN_ACCOUNT = "own", "Claimant's own bank account"
        JOINT_ACCOUNT = "joint", "Co-owners' agreed joint account"
        MORTGAGE_BANK = "mortgage", "Account designated by the mortgage bank"
        BLOCKED_ACCOUNT = "blocked", "Blocked account (abandoned property)"
        TREASURY_DISPUTE = "treasury_dispute", "Public treasury until the co-owners' dispute is resolved"
        TREASURY_NO_ACCOUNT = "treasury_no_account", "Public treasury (no account given within 30 days)"

    # ONE-TO-MANY: a claimant can be paid in several instalments. claim.payments.all()
    claim = models.ForeignKey(Claim, on_delete=models.CASCADE, related_name="payments")
    destination = models.CharField(max_length=20, choices=Destination.choices,
                                   default=Destination.OWN_ACCOUNT)
    amount = models.DecimalField("Amount (RWF)", max_digits=14, decimal_places=0)
    paid_on = models.DateField()
    reference = models.CharField("Bank reference", max_length=40)

    def __str__(self):
        return f"{self.amount} RWF to {self.claim.full_name}"


class CaseEvent(models.Model):
    """One line on a case's timeline."""

    # ONE-TO-MANY: one case has many timeline lines. case.events.all()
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
