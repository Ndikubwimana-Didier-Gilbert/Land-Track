from django.contrib import admin

from .models import Case, CaseEvent, Claim, ClaimDocument, Payment, Project


class ClaimInline(admin.TabularInline):
    model = Claim
    extra = 0


class CaseEventInline(admin.TabularInline):
    model = CaseEvent
    extra = 0


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ["name", "project_owner", "district", "purpose"]


@admin.register(Case)
class CaseAdmin(admin.ModelAdmin):
    list_display = ["reference", "project", "parcel", "stage", "approved_on"]
    list_filter = ["stage", "project"]
    search_fields = ["reference", "parcel__upi"]
    inlines = [ClaimInline, CaseEventInline]


class ClaimDocumentInline(admin.TabularInline):
    model = ClaimDocument
    extra = 0


@admin.register(Claim)
class ClaimAdmin(admin.ModelAdmin):
    list_display = ["full_name", "case", "relationship", "status", "share_percent"]
    list_filter = ["status", "relationship"]
    inlines = [ClaimDocumentInline]


admin.site.register(Payment)
admin.site.site_header = "LandTrack administration"
