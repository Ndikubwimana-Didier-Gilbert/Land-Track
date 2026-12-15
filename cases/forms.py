from django import forms
from django.utils import timezone

from registry.forms import BootstrapMixin
from registry.models import national_id_validator

from .models import Case, Claim, Payment, Project
from .validators import validate_scan

DATE_INPUT = forms.DateInput(attrs={"type": "date"})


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


class CaseValuationForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Case
        fields = ["valuation_amount", "approved_on"]
        widgets = {"approved_on": DATE_INPUT}

    def clean_approved_on(self):
        approved_on = self.cleaned_data["approved_on"]
        if approved_on and approved_on > timezone.localdate():
            raise forms.ValidationError("The approval date cannot be in the future.")
        return approved_on


class StageForm(BootstrapMixin, forms.Form):
    stage = forms.ChoiceField(choices=Case.Stage.choices)
    note = forms.CharField(required=False, max_length=300,
                           widget=forms.TextInput(attrs={"placeholder": "Optional note"}))


class ClaimForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Claim
        fields = ["full_name", "national_id", "relationship", "share_percent",
                  "bank_account", "phone"]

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
        fields = ["share_percent", "bank_account", "phone"]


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


class PaymentForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Payment
        fields = ["amount", "paid_on", "reference"]
        widgets = {"paid_on": DATE_INPUT}


class TrackCaseForm(BootstrapMixin, forms.Form):
    reference = forms.CharField(label="Case reference", max_length=20,
                                widget=forms.TextInput(attrs={"placeholder": "CMP-2026-00001"}))
    national_id = forms.CharField(
        label="Your national ID (optional)", required=False, validators=[national_id_validator],
        help_text="If you are a claimant, enter your ID to also see your own claim and papers.",
        widget=forms.TextInput(attrs={"inputmode": "numeric", "maxlength": 16}),
    )
