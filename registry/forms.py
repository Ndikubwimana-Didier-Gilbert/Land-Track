from django import forms

from .models import Application, Location, Owner, Ownership, Parcel, upi_validator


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


class ApplicationForm(BootstrapMixin, GroupedLocationMixin, forms.ModelForm):
    class Meta:
        model = Application
        fields = ["full_name", "national_id", "phone", "location", "size_sqm", "land_use"]
        widgets = {"national_id": forms.TextInput(attrs={"inputmode": "numeric", "maxlength": 16})}


class TrackApplicationForm(BootstrapMixin, forms.Form):
    reference = forms.CharField(label="Application reference", max_length=20,
                                widget=forms.TextInput(attrs={"placeholder": "APP-2026-00001"}))


class ApproveApplicationForm(BootstrapMixin, forms.Form):
    upi = forms.CharField(label="Official UPI", max_length=30, validators=[upi_validator],
                          widget=forms.TextInput(attrs={"placeholder": "1/02/03/04/1234"}))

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


OwnershipFormSet = forms.inlineformset_factory(
    Parcel, Ownership, form=OwnershipForm, formset=BaseOwnershipFormSet,
    extra=3, can_delete=False, min_num=1, validate_min=True,
)
