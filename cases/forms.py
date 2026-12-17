"""
Forms of the "cases" app. Most are ModelForms: Django builds the fields from the model,
we only list which fields to show in Meta.fields.

Validation methods (same idea as the slides):
  - clean_<field>()  checks one field, for example "the amount must be more than zero"
  - clean()          checks fields together, for example "this parcel already has a case"
Raising forms.ValidationError shows the message next to the field and the data is not saved.
"""
from django import forms
from django.utils import timezone

from registry.forms import BootstrapMixin
from registry.models import national_id_validator

from .models import Case, Claim, Payment, Project, ValuationItem, ValuationReport
from .validators import validate_scan

# type="date" makes the browser show a calendar picker.
DATE_INPUT = forms.DateInput(attrs={"type": "date"})


# BootstrapMixin (registry/forms.py) only adds the Bootstrap CSS class to every input.
class ProjectForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Project
        fields = ["name", "project_owner", "district", "purpose"]


class CaseOpenForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Case
        fields = ["project", "parcel", "valuation_amount", "approved_on"]
        widgets = {"approved_on": DATE_INPUT}

    def clean(self):
        cleaned = super().clean()
        project, parcel = cleaned.get("project"), cleaned.get("parcel")
        if project and parcel and Case.objects.filter(project=project, parcel=parcel).exists():
            raise forms.ValidationError("This parcel already has a case for this project.")
        return cleaned


def not_in_future(value, label):
    if value and value > timezone.localdate():
        raise forms.ValidationError(f"{label} cannot be in the future.")
    return value


class CaseValuationForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Case
        fields = ["valuation_amount", "report_approved_on", "approved_on", "works_started_on"]
        widgets = {"report_approved_on": DATE_INPUT, "approved_on": DATE_INPUT,
                   "works_started_on": DATE_INPUT}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        report = getattr(self.instance, "valuation_report", None) if self.instance.pk else None
        if self.instance.pk and self.instance.payments_started:
            field = self.fields["valuation_amount"]
            field.disabled = True
            field.help_text = "Payments have started, so the valuation can no longer change."
        elif report and report.items.exists():
            # The total comes from the valuation items, so it can't be typed in here.
            field = self.fields["valuation_amount"]
            field.disabled = True
            field.help_text = "Calculated from the valuation items below."

    def clean_report_approved_on(self):
        return not_in_future(self.cleaned_data["report_approved_on"], "The report approval date")

    def clean_approved_on(self):
        return not_in_future(self.cleaned_data["approved_on"], "The approval date")

    def clean_works_started_on(self):
        return not_in_future(self.cleaned_data["works_started_on"], "The works start date")


class ExtensionForm(BootstrapMixin, forms.ModelForm):
    """Art. 37: an agreed extension, at most one year after the 120 days, after paying 5%."""

    class Meta:
        model = Case
        fields = ["extension_agreed_on", "extension_until", "extension_penalty_paid_on"]
        widgets = {f: DATE_INPUT for f in fields}

    def clean(self):
        cleaned = super().clean()
        case = self.instance
        agreed, until, paid = (cleaned.get("extension_agreed_on"), cleaned.get("extension_until"),
                               cleaned.get("extension_penalty_paid_on"))
        if not (agreed or until or paid):
            return cleaned  # clearing the extension
        if case.deadline is None:
            raise forms.ValidationError("Set the approval date first: an extension runs on from the 120 days.")
        if not agreed or not until:
            raise forms.ValidationError("Enter both the date the extension was agreed and the new deadline.")
        if until <= case.deadline:
            raise forms.ValidationError(
                f"The extended deadline must be after the original deadline ({case.deadline:%d %b %Y}).")
        if until > case.latest_extension_date:
            raise forms.ValidationError(
                f"An extension cannot go past {case.latest_extension_date:%d %b %Y}: "
                "one year after the 120 days end (Art. 37).")
        not_in_future(agreed, "The agreement date")
        not_in_future(paid, "The 5% payment date")
        return cleaned


class PaymentArrangementsForm(BootstrapMixin, forms.ModelForm):
    """Art. 38: where compensation goes when it cannot go to each owner's own account."""

    class Meta:
        model = Case
        fields = ["accounts_requested_on", "co_owner_dispute", "joint_account", "mortgage_bank",
                  "abandoned"]
        widgets = {"accounts_requested_on": DATE_INPUT}

    def clean_accounts_requested_on(self):
        return not_in_future(self.cleaned_data["accounts_requested_on"], "The request date")


class StageForm(BootstrapMixin, forms.Form):
    stage = forms.ChoiceField(choices=Case.Stage.choices)
    note = forms.CharField(required=False, max_length=300,
                           widget=forms.TextInput(attrs={"placeholder": "Optional note"}))


class ClaimForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Claim
        fields = ["full_name", "national_id", "relationship", "is_married", "share_percent",
                  "bank_account", "phone"]

    # The view passes the case in, so clean_national_id() can look at the other claimants.
    def __init__(self, *args, case=None, **kwargs):
        self.case = case
        super().__init__(*args, **kwargs)

    def clean_national_id(self):
        national_id = self.cleaned_data["national_id"]
        if self.case and self.case.claims.filter(national_id=national_id).exists():
            raise forms.ValidationError("This person already has a claim on this case.")
        return national_id


class ClaimDetailsForm(BootstrapMixin, forms.ModelForm):
    """Share and bank details are often added later, once the family agrees."""

    class Meta:
        model = Claim
        fields = ["share_percent", "bank_account", "phone", "is_married"]


class DocumentReceivedForm(BootstrapMixin, forms.Form):
    received_on = forms.DateField(widget=DATE_INPUT, initial=timezone.localdate)
    scan = forms.FileField(
        required=False, validators=[validate_scan], label="Scanned copy",
        widget=forms.ClearableFileInput(attrs={"accept": ".pdf,.jpg,.jpeg,.png"}),
    )

    def clean_received_on(self):
        received_on = self.cleaned_data["received_on"]
        if received_on > timezone.localdate():
            raise forms.ValidationError("The date received cannot be in the future.")
        return received_on


class ValuationReportForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = ValuationReport
        fields = ["valuer_name", "valuer_irpv_number", "price_edition", "report_date"]
        widgets = {"report_date": DATE_INPUT}

    def clean_report_date(self):
        return not_in_future(self.cleaned_data["report_date"], "The report date")


class ValuationItemForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = ValuationItem
        fields = ["category", "description", "amount"]


class PaymentForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Payment
        fields = ["amount", "paid_on", "reference"]
        widgets = {"paid_on": DATE_INPUT}

    # The view passes the claim in, so clean_amount() can compare with the remaining balance.
    def __init__(self, *args, claim=None, **kwargs):
        self.claim = claim
        super().__init__(*args, **kwargs)

    def clean_amount(self):
        amount = self.cleaned_data["amount"]
        if amount <= 0:
            raise forms.ValidationError("The amount must be more than zero.")
        balance = self.claim.balance if self.claim else None
        if balance is not None and amount > balance:
            raise forms.ValidationError(
                f"This is more than the claimant's remaining balance of {balance:,.0f} RWF.")
        return amount

    def clean_paid_on(self):
        return not_in_future(self.cleaned_data["paid_on"], "The payment date")


# A plain Form (not a ModelForm): it saves nothing, it only reads the search boxes.
class TrackCaseForm(BootstrapMixin, forms.Form):
    reference = forms.CharField(label="Case reference", max_length=20,
                                widget=forms.TextInput(attrs={"placeholder": "CMP-2026-00001"}))
    national_id = forms.CharField(
        label="Your national ID (optional)", required=False, validators=[national_id_validator],
        help_text="If you are a claimant, enter your ID to also see your own claim and papers.",
        widget=forms.TextInput(attrs={"inputmode": "numeric", "maxlength": 16}),
    )
