from django.contrib import admin

from .models import Application, Location, Owner, Ownership, Parcel


class OwnershipInline(admin.TabularInline):
    model = Ownership
    extra = 1


@admin.register(Parcel)
class ParcelAdmin(admin.ModelAdmin):
    list_display = ["upi", "location", "size_sqm", "land_use"]
    list_filter = ["location__district", "land_use"]
    search_fields = ["upi"]
    inlines = [OwnershipInline]


@admin.register(Owner)
class OwnerAdmin(admin.ModelAdmin):
    list_display = ["full_name", "national_id", "phone"]
    search_fields = ["full_name", "national_id"]


@admin.register(Location)
class LocationAdmin(admin.ModelAdmin):
    list_display = ["district", "sector"]
    list_filter = ["district"]


@admin.register(Application)
class ApplicationAdmin(admin.ModelAdmin):
    list_display = ["reference", "full_name", "location", "status", "processed_by", "created_at"]
    list_filter = ["status"]
    search_fields = ["reference", "full_name", "national_id"]
