"""Request / response shapes for the mobile app API. These also drive the generated API docs."""
from django.contrib.auth import password_validation
from django.utils import timezone
from rest_framework import serializers

from accounts.models import User
from ambulances.models import Ambulance, AmbulanceTrip
from hms.models import Appointment, Department, Doctor, Patient
from hospitals.models import Hospital, HospitalRequest


# --------------------------------------------------------------------------- common
class DetailSerializer(serializers.Serializer):
    detail = serializers.CharField()


# --------------------------------------------------------------------------- account
class AppUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "email", "full_name", "phone", "gender", "country", "avatar", "date_joined"]
        read_only_fields = ["id", "email", "date_joined"]


class AuthResponseSerializer(serializers.Serializer):
    access = serializers.CharField(help_text="JWT access token. Send as `Authorization: Bearer <access>`. Valid for 60 minutes.")
    refresh = serializers.CharField(help_text="Refresh token for auth/refresh/. Valid for 7 days; each refresh returns a new one.")
    user = AppUserSerializer()


class RegisterSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=150)
    email = serializers.EmailField()
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    gender = serializers.ChoiceField(choices=User.Gender.choices, required=False, allow_blank=True)
    password = serializers.CharField(write_only=True, min_length=8, style={"input_type": "password"})

    def validate_email(self, value):
        value = value.strip().lower()
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return value

    def validate(self, attrs):
        candidate = User(email=attrs["email"], full_name=attrs["full_name"])
        password_validation.validate_password(attrs["password"], candidate)
        return attrs

    def create(self, validated_data):
        password = validated_data.pop("password")
        return User.objects.create_user(password=password, **validated_data)


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, style={"input_type": "password"})


class LogoutSerializer(serializers.Serializer):
    refresh = serializers.CharField(help_text="The refresh token to revoke.")


class ForgotPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField()


class VerifyResetCodeSerializer(serializers.Serializer):
    email = serializers.EmailField()
    code = serializers.RegexField(r"^\s*\d{6}\s*$", help_text="The 6-digit code from the email.",
                                  error_messages={"invalid": "Enter the 6-digit code."})


class ResetTokenSerializer(serializers.Serializer):
    reset_token = serializers.CharField(help_text="Send this to auth/reset-password/ within 10 minutes.")


class ResetPasswordSerializer(serializers.Serializer):
    reset_token = serializers.CharField()
    new_password = serializers.CharField(write_only=True, min_length=8, style={"input_type": "password"})

    def validate_new_password(self, value):
        password_validation.validate_password(value)
        return value


class AppChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(write_only=True, style={"input_type": "password"})
    new_password = serializers.CharField(write_only=True, min_length=8, style={"input_type": "password"})

    def validate_current_password(self, value):
        if not self.context["request"].user.check_password(value):
            raise serializers.ValidationError("Current password is incorrect.")
        return value

    def validate_new_password(self, value):
        password_validation.validate_password(value, self.context["request"].user)
        return value


class DeleteAccountSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True, style={"input_type": "password"}, help_text="Confirm with the account password.")


class PatientProfileSerializer(serializers.ModelSerializer):
    age = serializers.IntegerField(read_only=True)

    class Meta:
        model = Patient
        fields = [
            "id", "mrn", "first_name", "last_name", "gender", "date_of_birth", "age", "blood_group", "phone",
            "address", "city", "emergency_contact_name", "emergency_contact_phone", "allergies", "medical_notes",
        ]
        read_only_fields = ["id", "mrn", "age"]

    def validate_date_of_birth(self, value):
        if value and value > timezone.localdate():
            raise serializers.ValidationError("Date of birth can't be in the future.")
        return value


# --------------------------------------------------------------------------- directory
class AppDepartmentSerializer(serializers.ModelSerializer):
    doctor_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Department
        fields = ["id", "name", "code", "description", "location", "phone", "doctor_count"]


class AppDoctorSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)
    department_name = serializers.CharField(source="department.name", read_only=True, default="")
    distance_km = serializers.FloatField(read_only=True, required=False, allow_null=True,
                                         help_text="Only when lat/lng are sent.")

    class Meta:
        model = Doctor
        fields = [
            "id", "full_name", "gender", "designation", "specialization", "qualification", "department", "department_name",
            "experience_years", "consultation_fee", "available_days", "shift_start", "shift_end", "chamber",
            "latitude", "longitude", "phone", "bio", "distance_km",
        ]


class SlotSerializer(serializers.Serializer):
    time = serializers.TimeField(format="%H:%M")
    available = serializers.BooleanField()


class SlotsResponseSerializer(serializers.Serializer):
    date = serializers.DateField()
    works_this_day = serializers.BooleanField()
    slot_minutes = serializers.IntegerField()
    slots = SlotSerializer(many=True)


class AppHospitalSerializer(serializers.ModelSerializer):
    address = serializers.CharField(read_only=True)
    is_managed = serializers.SerializerMethodField(help_text="True once a manager has claimed it. False = 'currently unclaimed'.")
    distance_km = serializers.FloatField(read_only=True, required=False, allow_null=True, help_text="Only when lat/lng are sent.")

    class Meta:
        model = Hospital
        fields = [
            "id", "name", "hospital_type", "phone", "email", "address", "street", "city", "state", "country",
            "website", "facebook", "twitter", "instagram", "other_platform", "other_link",
            "services", "specialties", "emergency_available", "bed_capacity", "operating_hours",
            "latitude", "longitude", "is_managed", "distance_km",
        ]

    def get_is_managed(self, obj) -> bool:
        return obj.manager_id is not None


class HospitalClaimSerializer(serializers.Serializer):
    first_name = serializers.CharField(max_length=100)
    last_name = serializers.CharField(max_length=100, required=False, allow_blank=True)


class HospitalSubmitSerializer(serializers.ModelSerializer):
    """'Can't find your hospital? Add it manually' — same fields as the app's information form."""

    first_name = serializers.CharField(max_length=100, write_only=True)
    last_name = serializers.CharField(max_length=100, required=False, allow_blank=True, write_only=True)

    class Meta:
        model = Hospital
        fields = [
            "first_name", "last_name", "name", "hospital_type", "phone", "email", "street", "city", "state", "country",
            "website", "facebook", "twitter", "instagram", "other_platform", "other_link", "latitude", "longitude",
        ]
        extra_kwargs = {"hospital_type": {"required": False}}


class AppHospitalMiniSerializer(serializers.ModelSerializer):
    address = serializers.CharField(read_only=True)

    class Meta:
        model = Hospital
        fields = ["id", "name", "address", "is_active"]


class AppHospitalRequestSerializer(serializers.ModelSerializer):
    hospital = AppHospitalMiniSerializer(read_only=True)

    class Meta:
        model = HospitalRequest
        fields = ["id", "type", "status", "hospital", "first_name", "last_name", "admin_note", "created_at", "reviewed_at"]


# --------------------------------------------------------------------------- appointments
class AppDoctorMiniSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)
    department_name = serializers.CharField(source="department.name", read_only=True, default="")

    class Meta:
        model = Doctor
        fields = ["id", "full_name", "designation", "specialization", "department_name", "chamber", "phone"]


class AppAppointmentSerializer(serializers.ModelSerializer):
    doctor = AppDoctorMiniSerializer(read_only=True)
    can_cancel = serializers.SerializerMethodField()

    class Meta:
        model = Appointment
        fields = ["id", "doctor", "date", "time", "type", "reason", "status", "fee", "created_at", "can_cancel"]

    def get_can_cancel(self, obj) -> bool:
        return obj.status == Appointment.Status.SCHEDULED and obj.date >= timezone.localdate()


class AppointmentBookSerializer(serializers.Serializer):
    doctor = serializers.PrimaryKeyRelatedField(queryset=Doctor.objects.filter(is_active=True))
    date = serializers.DateField()
    time = serializers.TimeField(help_text="Pick a free slot from doctors/{id}/slots/.")
    type = serializers.ChoiceField(choices=Appointment.Type.choices, default=Appointment.Type.CONSULTATION)
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True)


# --------------------------------------------------------------------------- ambulance
class AmbulanceOptionSerializer(serializers.Serializer):
    type = serializers.ChoiceField(choices=Ambulance.Type.choices)
    label = serializers.CharField()
    available = serializers.BooleanField(help_text="False = none of this type is free right now.")
    eta_minutes = serializers.IntegerField(allow_null=True, help_text="Minutes for the nearest free one to reach the pickup.")
    fare = serializers.FloatField(allow_null=True, help_text="Estimated fare in BDT for this trip.")


class NearbyHospitalSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    address = serializers.CharField()
    emergency_available = serializers.BooleanField()
    latitude = serializers.FloatField()
    longitude = serializers.FloatField()
    distance_km = serializers.FloatField()


class AmbulanceQuoteSerializer(serializers.Serializer):
    nearest_hospitals = NearbyHospitalSerializer(many=True)
    night_pricing = serializers.BooleanField()
    trip_km = serializers.FloatField(allow_null=True)
    trip_minutes = serializers.IntegerField(allow_null=True)
    options = AmbulanceOptionSerializer(many=True)


class AmbulanceRequestSerializer(serializers.Serializer):
    pickup_lat = serializers.DecimalField(max_digits=9, decimal_places=6)
    pickup_lng = serializers.DecimalField(max_digits=9, decimal_places=6)
    pickup_address = serializers.CharField(max_length=255, required=False, allow_blank=True)
    destination_hospital = serializers.PrimaryKeyRelatedField(
        queryset=Hospital.objects.filter(is_active=True, latitude__isnull=False), required=False, allow_null=True,
    )
    destination_lat = serializers.DecimalField(max_digits=9, decimal_places=6, required=False, allow_null=True)
    destination_lng = serializers.DecimalField(max_digits=9, decimal_places=6, required=False, allow_null=True)
    destination_address = serializers.CharField(max_length=255, required=False, allow_blank=True)
    ambulance_type = serializers.ChoiceField(choices=Ambulance.Type.choices, required=False, allow_blank=True,
                                             help_text="Leave empty for the fastest ambulance of any type.")
    patient_name = serializers.CharField(max_length=150, required=False, allow_blank=True, help_text="Defaults to your name.")
    contact_phone = serializers.CharField(max_length=30, required=False, allow_blank=True, help_text="Defaults to your phone.")
    notes = serializers.CharField(required=False, allow_blank=True)


class AppAmbulanceSerializer(serializers.ModelSerializer):
    type_label = serializers.CharField(source="get_type_display", read_only=True)
    last_seen_seconds = serializers.SerializerMethodField()

    class Meta:
        model = Ambulance
        fields = ["vehicle_no", "type", "type_label", "driver_name", "driver_phone", "latitude", "longitude",
                  "speed_kmh", "last_seen_seconds"]

    def get_last_seen_seconds(self, obj) -> int | None:
        return int((timezone.now() - obj.last_seen_at).total_seconds()) if obj.last_seen_at else None


class AppAmbulanceTripSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    ambulance = AppAmbulanceSerializer(read_only=True)
    remaining_km = serializers.SerializerMethodField(help_text="Road km left to the current target (pickup, then hospital).")
    eta_minutes = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()

    class Meta:
        model = AmbulanceTrip
        fields = [
            "id", "status", "status_label", "ambulance", "patient_name", "contact_phone",
            "pickup_address", "pickup_lat", "pickup_lng", "destination_hospital", "destination_address",
            "destination_lat", "destination_lng", "distance_km", "estimated_fare", "fare_breakdown", "final_fare",
            "remaining_km", "eta_minutes", "can_cancel", "created_at", "picked_up_at", "completed_at", "cancelled_at",
        ]

    def _remaining(self, obj):
        from ambulances.pricing import road_km

        amb = obj.ambulance
        if obj.status not in AmbulanceTrip.ACTIVE or amb.latitude is None:
            return None
        target = (obj.pickup_lat, obj.pickup_lng) if obj.status == AmbulanceTrip.Status.DISPATCHED else (obj.destination_lat, obj.destination_lng)
        return road_km(amb.latitude, amb.longitude, *target)

    def get_remaining_km(self, obj) -> float | None:
        return self._remaining(obj)

    def get_eta_minutes(self, obj) -> int | None:
        from ambulances.pricing import travel_minutes

        km = self._remaining(obj)
        return travel_minutes(km) if km is not None else None

    def get_can_cancel(self, obj) -> bool:
        return obj.status == AmbulanceTrip.Status.DISPATCHED
