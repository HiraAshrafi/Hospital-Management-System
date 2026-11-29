from drf_spectacular.utils import extend_schema_serializer
from rest_framework import serializers

from accounts.models import User

from .models import Hospital, HospitalRequest


def validate_coordinates(attrs, instance=None):
    """Latitude/longitude must be in range and set together (or both cleared)."""
    lat = attrs.get("latitude", getattr(instance, "latitude", None))
    lng = attrs.get("longitude", getattr(instance, "longitude", None))
    if (lat is None) != (lng is None):
        raise serializers.ValidationError({"latitude": "Set both latitude and longitude, or leave both empty."})
    if lat is not None and not -90 <= lat <= 90:
        raise serializers.ValidationError({"latitude": "Latitude must be between -90 and 90."})
    if lng is not None and not -180 <= lng <= 180:
        raise serializers.ValidationError({"longitude": "Longitude must be between -180 and 180."})


class UserMiniSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "email", "full_name", "phone", "avatar"]


class HospitalSerializer(serializers.ModelSerializer):
    address = serializers.CharField(read_only=True)
    manager = UserMiniSerializer(read_only=True)
    created_by = UserMiniSerializer(read_only=True)
    pending_requests = serializers.SerializerMethodField()
    services = serializers.ListField(child=serializers.CharField(max_length=100), required=False)
    specialties = serializers.ListField(child=serializers.CharField(max_length=100), required=False)

    class Meta:
        model = Hospital
        fields = [
            "id", "name", "hospital_type", "phone", "email",
            "street", "city", "state", "country", "address",
            "website", "facebook", "twitter", "instagram", "other_platform", "other_link",
            "services", "specialties", "emergency_available", "bed_capacity", "operating_hours",
            "latitude", "longitude",
            "is_active", "manager", "manager_assigned_at", "pending_requests",
            "created_by", "created_at", "updated_at",
        ]
        read_only_fields = ["manager_assigned_at", "created_at", "updated_at"]

    def get_pending_requests(self, obj) -> int:
        return getattr(obj, "pending_requests", 0)

    def validate_bed_capacity(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("Bed capacity cannot be negative.")
        return value

    def validate(self, attrs):
        validate_coordinates(attrs, self.instance)
        platform = attrs.get("other_platform", getattr(self.instance, "other_platform", ""))
        link = attrs.get("other_link", getattr(self.instance, "other_link", ""))
        if link and not platform:
            raise serializers.ValidationError({"other_platform": "Choose which platform this link is for."})
        return attrs


class HospitalMiniSerializer(serializers.ModelSerializer):
    address = serializers.CharField(read_only=True)

    class Meta:
        model = Hospital
        fields = ["id", "name", "address", "city", "country", "is_active", "manager"]


@extend_schema_serializer(component_name="HospitalManagerRequest")  # "HospitalRequest" is taken by the split request schema
class HospitalRequestSerializer(serializers.ModelSerializer):
    hospital = HospitalMiniSerializer(read_only=True)
    user = UserMiniSerializer(read_only=True)
    reviewed_by = UserMiniSerializer(read_only=True)
    claimant_name = serializers.CharField(read_only=True)

    class Meta:
        model = HospitalRequest
        fields = [
            "id", "hospital", "user", "type", "first_name", "last_name", "claimant_name",
            "status", "admin_note", "reviewed_by", "reviewed_at", "created_at",
        ]
        read_only_fields = fields


class RequestReviewSerializer(serializers.Serializer):
    note = serializers.CharField(required=False, allow_blank=True, max_length=2000)
