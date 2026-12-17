# Custom template filters. In a template: {% load landtrack %} then {{ amount|rwf }}.
from django import template
from django.contrib.humanize.templatetags.humanize import intcomma

register = template.Library()

# One colour per status, used for badges everywhere so meanings stay consistent.
STATUS_COLOURS = {
    "submitted": "secondary", "approved": "success", "rejected": "danger",
    "pending": "warning", "verified": "success",
    "missing": "danger", "received": "success",
    "valuation": "secondary", "verification": "warning", "ready": "info",
    "paid": "success", "closed": "dark", "retracted": "dark",
}


@register.filter
def status_colour(value):
    return STATUS_COLOURS.get(value, "secondary")


@register.filter
def rwf(value):
    """Format money as e.g. 12,500,000 RWF."""
    if value in (None, ""):
        return "-"
    return f"{intcomma(int(value))} RWF"


@register.filter
def abs_value(value):
    return abs(value) if value is not None else value
