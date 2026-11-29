from django.contrib import admin

from .models import Admission, Bed, BedAssignment, Ward


class BedInline(admin.TabularInline):
    model = Bed
    extra = 0


@admin.register(Ward)
class WardAdmin(admin.ModelAdmin):
    list_display = ["name", "ward_type", "floor", "gender", "daily_rate", "is_active"]
    list_filter = ["ward_type", "is_active"]
    inlines = [BedInline]


class BedAssignmentInline(admin.TabularInline):
    model = BedAssignment
    extra = 0
    readonly_fields = ["bed", "started_at", "ended_at", "daily_rate", "reason", "moved_by"]


@admin.register(Admission)
class AdmissionAdmin(admin.ModelAdmin):
    list_display = ["admission_no", "patient", "doctor", "admission_type", "status", "admitted_at", "discharged_at"]
    list_filter = ["status", "admission_type"]
    search_fields = ["admission_no", "patient__first_name", "patient__last_name", "patient__mrn"]
    inlines = [BedAssignmentInline]
    readonly_fields = ["status", "current_bed"]
