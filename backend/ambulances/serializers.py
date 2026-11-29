from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from hms.models import Patient
from hospitals.models import Hospital
from hospitals.serializers import validate_coordinates

from .models import Ambulance, AmbulanceTrip
from .pricing import DEFAULT_RATES
from .services import is_online


class AmbulanceSerializer(serializers.ModelSerializer):
    base_hospital_name = serializers.CharField(source="base_hospital.name", read_only=True, default="")
    is_online = serializers.SerializerMethodField()
    last_seen_seconds = serializers.SerializerMethodField()
    active_trip = serializers.SerializerMethodField()

    class Meta:
        model = Ambulance
        fields = [
            "id", "vehicle_no", "type", "driver_name", "driver_phone", "driver_license",
            "base_hospital", "base_hospital_name", "base_fare", "per_km_rate", "min_fare", "status",
            "latitude", "longitude", "speed_kmh", "last_seen_at", "is_online", "last_seen_seconds",
            "active_trip", "tracking_token", "notes", "created_at", "updated_at",
        ]
        read_only_fields = ["latitude", "longitude", "speed_kmh", "last_seen_at", "tracking_token", "created_at", "updated_at"]
        extra_kwargs = {"base_fare": {"required": False}, "per_km_rate": {"required": False}, "min_fare": {"required": False}}

    def get_is_online(self, obj) -> bool:
        return is_online(obj)

    def get_last_seen_seconds(self, obj) -> int | None:
        return int((timezone.now() - obj.last_seen_at).total_seconds()) if obj.last_seen_at else None

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_active_trip(self, obj):
        trip = next((t for t in getattr(obj, "active_trips", []) if t), None)
        return {"id": trip.pk, "status": trip.status} if trip else None

    def validate(self, attrs):
        # New ambulances get the suggested rates for their type unless rates were entered.
        if self.instance is None:
            base, per_km, minimum = DEFAULT_RATES[attrs.get("type", Ambulance.Type.BASIC)]
            attrs.setdefault("base_fare", base)
            attrs.setdefault("per_km_rate", per_km)
            attrs.setdefault("min_fare", minimum)
        for field in ("base_fare", "per_km_rate", "min_fare"):
            if field in attrs and attrs[field] < 0:
                raise serializers.ValidationError({field: "Must be zero or more."})
        status = attrs.get("status")
        if self.instance and status and status != self.instance.status:
            busy = self.instance.trips.filter(status__in=AmbulanceTrip.ACTIVE).exists()
            if busy and status != Ambulance.Status.ON_TRIP:
                raise serializers.ValidationError({"status": "Finish or cancel the active trip first."})
            if not busy and status == Ambulance.Status.ON_TRIP:
                raise serializers.ValidationError({"status": "An ambulance goes on trip by dispatching it."})
        return attrs


class AmbulanceMiniSerializer(serializers.ModelSerializer):
    class Meta:
        model = Ambulance
        fields = ["id", "vehicle_no", "type", "driver_name", "driver_phone"]


class TripSerializer(serializers.ModelSerializer):
    ambulance_info = AmbulanceMiniSerializer(source="ambulance", read_only=True)
    destination_hospital_name = serializers.CharField(source="destination_hospital.name", read_only=True, default="")
    patient_mrn = serializers.CharField(source="patient.mrn", read_only=True, default="")

    class Meta:
        model = AmbulanceTrip
        fields = [
            "id", "ambulance", "ambulance_info", "patient", "patient_mrn", "patient_name", "contact_phone",
            "pickup_address", "pickup_lat", "pickup_lng",
            "destination_hospital", "destination_hospital_name", "destination_address", "destination_lat", "destination_lng",
            "distance_km", "estimated_fare", "fare_breakdown", "final_fare", "status", "notes",
            "created_at", "picked_up_at", "completed_at", "cancelled_at",
        ]
        read_only_fields = fields


class TripCreateSerializer(serializers.Serializer):
    ambulance = serializers.PrimaryKeyRelatedField(queryset=Ambulance.objects.all())
    patient = serializers.PrimaryKeyRelatedField(queryset=Patient.objects.all(), required=False, allow_null=True)
    patient_name = serializers.CharField(max_length=150)
    contact_phone = serializers.CharField(max_length=30)
    pickup_address = serializers.CharField(max_length=255, required=False, allow_blank=True)
    pickup_lat = serializers.DecimalField(max_digits=9, decimal_places=6)
    pickup_lng = serializers.DecimalField(max_digits=9, decimal_places=6)
    destination_hospital = serializers.PrimaryKeyRelatedField(queryset=Hospital.objects.all(), required=False, allow_null=True)
    destination_address = serializers.CharField(max_length=255, required=False, allow_blank=True)
    destination_lat = serializers.DecimalField(max_digits=9, decimal_places=6, required=False, allow_null=True)
    destination_lng = serializers.DecimalField(max_digits=9, decimal_places=6, required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True)

    def validate(self, attrs):
        validate_coordinates({"latitude": attrs["pickup_lat"], "longitude": attrs["pickup_lng"]})
        hospital = attrs.get("destination_hospital")
        if hospital is not None:
            if hospital.latitude is None:
                raise serializers.ValidationError({"destination_hospital": "This hospital has no map location yet."})
            attrs["destination_lat"], attrs["destination_lng"] = hospital.latitude, hospital.longitude
        if attrs.get("destination_lat") is None or attrs.get("destination_lng") is None:
            raise serializers.ValidationError({"destination_hospital": "Choose a destination hospital or a point on the map."})
        validate_coordinates({"latitude": attrs["destination_lat"], "longitude": attrs["destination_lng"]})
        return attrs
