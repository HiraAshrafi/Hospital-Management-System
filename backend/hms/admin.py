from django.contrib import admin

from .models import Appointment, Department, Doctor, Patient


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ["name", "code", "location", "head", "is_active"]
    list_filter = ["is_active"]
    search_fields = ["name", "code"]
    raw_id_fields = ["head"]


@admin.register(Doctor)
class DoctorAdmin(admin.ModelAdmin):
    list_display = ["__str__", "department", "specialization", "consultation_fee", "is_active"]
    list_filter = ["is_active", "department"]
    search_fields = ["first_name", "last_name", "specialization", "registration_no"]


@admin.register(Patient)
class PatientAdmin(admin.ModelAdmin):
    list_display = ["mrn", "first_name", "last_name", "gender", "blood_group", "phone", "created_at"]
    list_filter = ["gender", "blood_group", "is_active"]
    search_fields = ["mrn", "first_name", "last_name", "phone", "email"]


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = ["date", "time", "patient", "doctor", "type", "status", "fee"]
    list_filter = ["status", "type", "date"]
    search_fields = ["patient__first_name", "patient__last_name", "patient__mrn", "doctor__last_name"]
    raw_id_fields = ["patient", "doctor", "created_by"]
    date_hierarchy = "date"
