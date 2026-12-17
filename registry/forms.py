"""
Forms of the "registry" app.

A ModelForm builds its fields from a model (class Meta: model = ..., fields = [...]),
checks what the user typed, and can save it. A plain forms.Form is used when nothing is
saved directly (for example the "reason for rejection" box).
"""
from django import forms

from cases.validators import validate_scan

from .models import Application, ApplicationDocument, Location, Owner, Ownership, Parcel, upi_validator

D = ApplicationDocument.DocType


# A mixin is a small class that adds one behaviour to other classes.
# This one adds Bootstrap's CSS classes to every field, so the HTML looks right without
# writing the class in every template.
class BootstrapMixin:
    """Add Bootstrap classes to every field so templates stay simple."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, (forms.Select, forms.SelectMultiple)):
                widget.attrs.setdefault("class", "form-select")
            elif isinstance(widget, forms.CheckboxInput):
                widget.attrs.setdefault("class", "form-check-input")
            else:
                widget.attrs.setdefault("class", "form-control")


# With 416 sectors, one long list is hard to use. Grouping by district shows
# the district as a heading in the dropdown (an <optgroup>).
def grouped_location_choices():
    """Sectors grouped under their district, so the dropdown is easy to scan."""
    groups = {}
    for location in Location.objects.all():  # ordered by district, then sector
        groups.setdefault(location.district, []).append((location.pk, location.sector))
    return [("", "Choose a sector")] + list(groups.items())


class GroupedLocationMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["location"].choices = grouped_location_choices()
        self.fields["location"].label = "Sector (district)"


# A FileField for one paper. validate_scan (cases/validators.py) accepts only real
# PDF, JPG or PNG files of at most 5 MB.
def scan_field(doc_type, required, help_text=""):
    return forms.FileField(
        label=D(doc_type).label, required=required, validators=[validate_scan],
        help_text=help_text or "PDF, JPG or PNG, up to 5 MB.",
        widget=forms.ClearableFileInput(attrs={"accept": ".pdf,.jpg,.jpeg,.png"}),
    )


class ApplicationForm(BootstrapMixin, GroupedLocationMixin, forms.ModelForm):
    """First registration, with the papers Irembo / the National Land Authority ask for."""

    # Extra fields that are not in the Application model: the uploaded papers.
    # The view saves them as ApplicationDocument rows after the application itself is saved.
    confirmation = scan_field(D.CONFIRMATION_SHEET, True,
                              "The sheet showing your parcel's UPI. PDF, JPG or PNG, up to 5 MB.")
    cell_committee = scan_field(D.CELL_COMMITTEE, True,
                                "Issued by your cell land committee. It shows how you got the land. "
                                "PDF, JPG or PNG, up to 5 MB.")
    civil_status = scan_field(D.CIVIL_STATUS, False, "Only if you are married.")
    spouse_agreement = scan_field(D.SPOUSE_AGREEMENT, False, "Only if you are married.")

    # Form field name -> document type, in the order they are saved.
    PAPERS = {"confirmation": D.CONFIRMATION_SHEET, "cell_committee": D.CELL_COMMITTEE,
              "civil_status": D.CIVIL_STATUS, "spouse_agreement": D.SPOUSE_AGREEMENT}

    class Meta:
        model = Application
        fields = ["full_name", "national_id", "phone", "location", "upi", "size_sqm", "land_use",
                  "is_married"]
        labels = {"national_id": "National ID"}
        widgets = {"national_id": forms.TextInput(attrs={"inputmode": "numeric", "maxlength": 16}),
                   "upi": forms.TextInput(attrs={"placeholder": "1/02/03/04/1234"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["upi"].required = True

    # clean() runs after each field was checked. We use it for a rule that involves two fields:
    # if "I am married" is ticked, the two marriage papers become required.
    def clean(self):
        cleaned = super().clean()
        if cleaned.get("is_married"):
            for name in ("civil_status", "spouse_agreement"):
                if not cleaned.get(name) and name not in self.errors:
                    self.add_error(name, "Married applicants must attach this paper.")
        return cleaned

    def uploaded_papers(self):
        """(document type, uploaded file) for every paper that was attached."""
        return [(doc_type, self.cleaned_data[name]) for name, doc_type in self.PAPERS.items()
                if self.cleaned_data.get(name)]


# The officer's three tick boxes (one ModelForm field per BooleanField).
class ApplicationChecksForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Application
        fields = list(Application.CHECKS)


class ApplicationDocumentForm(BootstrapMixin, forms.Form):
    """Staff add a paper the applicant brought to the office (or replace a bad scan)."""

    doc_type = forms.ChoiceField(label="Paper", choices=D.choices)
    scan = forms.FileField(label="Scanned copy", validators=[validate_scan],
                           help_text="PDF, JPG or PNG, up to 5 MB.")


class TrackApplicationForm(BootstrapMixin, forms.Form):
    reference = forms.CharField(label="Application reference", max_length=20,
                                widget=forms.TextInput(attrs={"placeholder": "APP-2026-00001"}))


class ApproveApplicationForm(BootstrapMixin, forms.Form):
    upi = forms.CharField(label="Official UPI", max_length=30, validators=[upi_validator],
                          widget=forms.TextInput(attrs={"placeholder": "1/02/03/04/1234"}))

    # clean_<fieldname>() checks one field. Raising ValidationError shows the message under that field.
    def clean_upi(self):
        upi = self.cleaned_data["upi"]
        if Parcel.objects.filter(upi=upi).exists():
            raise forms.ValidationError("A parcel with this UPI is already registered.")
        return upi


class RejectApplicationForm(BootstrapMixin, forms.Form):
    reason = forms.CharField(label="Reason for rejection", widget=forms.Textarea(attrs={"rows": 3}))


class LocationForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Location
        fields = ["district", "sector"]


class OwnerForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Owner
        fields = ["full_name", "national_id", "phone"]


class ParcelForm(BootstrapMixin, GroupedLocationMixin, forms.ModelForm):
    class Meta:
        model = Parcel
        fields = ["upi", "location", "size_sqm", "land_use"]


class OwnershipForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Ownership
        fields = ["owner", "share_percent"]


# A formset is a list of the same small form (here: owner + share). This clean() checks all rows together.
class BaseOwnershipFormSet(forms.BaseInlineFormSet):
    """Owners' shares must add up to exactly 100% and nobody may be listed twice."""

    def clean(self):
        super().clean()
        if any(self.errors):
            return
        total, seen = 0, set()
        for form in self.forms:
            owner = form.cleaned_data.get("owner")
            if not owner:
                continue
            if owner in seen:
                raise forms.ValidationError(f"{owner.full_name} is listed more than once.")
            seen.add(owner)
            total += form.cleaned_data.get("share_percent") or 0
        if total != 100:
            raise forms.ValidationError(f"Owners' shares add up to {total}%. They must add up to 100%.")


# inlineformset_factory builds a formset for the rows that belong to one parent (Ownership rows of one Parcel).
# extra=3: show three empty rows; min_num=1: at least one owner.
OwnershipFormSet = forms.inlineformset_factory(
    Parcel, Ownership, form=OwnershipForm, formset=BaseOwnershipFormSet,
    extra=3, can_delete=False, min_num=1, validate_min=True,
)
