from django.contrib import admin

from .models import Ambulance, AmbulanceTrip


@admin.register(Ambulance)
class AmbulanceAdmin(admin.ModelAdmin):
    list_display = ["vehicle_no", "type", "driver_name", "driver_phone", "status", "last_seen_at"]
    list_filter = ["status", "type"]
    search_fields = ["vehicle_no", "driver_name", "driver_phone"]
    readonly_fields = ["tracking_token", "latitude", "longitude", "speed_kmh", "last_seen_at"]


@admin.register(AmbulanceTrip)
class AmbulanceTripAdmin(admin.ModelAdmin):
    list_display = ["id", "ambulance", "patient_name", "status", "distance_km", "estimated_fare", "final_fare", "created_at"]
    list_filter = ["status"]
    search_fields = ["patient_name", "contact_phone", "ambulance__vehicle_no"]
    raw_id_fields = ["ambulance", "patient", "destination_hospital", "dispatched_by"]
