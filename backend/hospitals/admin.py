from django.contrib import admin

from .models import Hospital, HospitalRequest


class HospitalRequestInline(admin.TabularInline):
    model = HospitalRequest
    fk_name = "hospital"
    extra = 0
    fields = ["user", "type", "first_name", "last_name", "status", "reviewed_by", "reviewed_at", "created_at"]
    readonly_fields = ["created_at"]
    raw_id_fields = ["user", "reviewed_by"]


@admin.register(Hospital)
class HospitalAdmin(admin.ModelAdmin):
    list_display = ["name", "hospital_type", "city", "country", "manager", "is_active", "created_at"]
    list_filter = ["hospital_type", "is_active", "emergency_available", "country"]
    search_fields = ["name", "city", "state", "country", "phone", "email"]
    raw_id_fields = ["manager", "created_by"]
    inlines = [HospitalRequestInline]
    fieldsets = (
        (None, {"fields": ("name", "hospital_type", "phone", "email", "is_active")}),
        ("Address", {"fields": ("street", "city", "state", "country")}),
        ("Hospital details", {"fields": ("services", "specialties", "emergency_available", "bed_capacity", "operating_hours")}),
        ("Online", {"fields": ("website", "facebook", "twitter", "instagram", "other_platform", "other_link")}),
        ("Management", {"fields": ("manager", "manager_assigned_at", "created_by")}),
    )


@admin.register(HospitalRequest)
class HospitalRequestAdmin(admin.ModelAdmin):
    list_display = ["hospital", "first_name", "last_name", "user", "type", "status", "created_at"]
    list_filter = ["status", "type"]
    search_fields = ["hospital__name", "first_name", "last_name", "user__email"]
    raw_id_fields = ["hospital", "user", "reviewed_by"]
