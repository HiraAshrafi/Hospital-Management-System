from datetime import timedelta

from django.utils import timezone
from rest_framework import serializers

from hms.models import Doctor, Patient
from hms.serializers import DoctorMiniSerializer, PatientMiniSerializer

from .models import Admission, Bed, BedAssignment, Ward


class WardSerializer(serializers.ModelSerializer):
    department_name = serializers.CharField(source="department.name", read_only=True, default="")
    ward_type_label = serializers.CharField(source="get_ward_type_display", read_only=True)
    is_icu = serializers.BooleanField(read_only=True)
    total_beds = serializers.IntegerField(read_only=True, default=0)
    occupied = serializers.IntegerField(read_only=True, default=0)
    available = serializers.IntegerField(read_only=True, default=0)
    cleaning = serializers.IntegerField(read_only=True, default=0)
    out_of_service = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Ward
        fields = ["id", "name", "code", "ward_type", "ward_type_label", "is_icu", "department", "department_name", "floor",
                  "gender", "daily_rate", "phone", "description", "is_active",
                  "total_beds", "occupied", "available", "cleaning", "out_of_service", "created_at", "updated_at"]
        read_only_fields = ["created_at", "updated_at"]

    def validate_daily_rate(self, value):
        if value < 0:
            raise serializers.ValidationError("Rate can't be negative.")
        return value


class OccupantSerializer(serializers.Serializer):
    admission_id = serializers.IntegerField()
    admission_no = serializers.CharField()
    patient_id = serializers.IntegerField()
    patient_name = serializers.CharField()
    mrn = serializers.CharField()
    gender = serializers.CharField()
    age = serializers.IntegerField(allow_null=True)
    doctor_name = serializers.CharField()
    admitted_at = serializers.DateTimeField()
    days = serializers.IntegerField()
    admission_type = serializers.CharField()


class BedSerializer(serializers.ModelSerializer):
    ward_name = serializers.CharField(source="ward.name", read_only=True)
    ward_type = serializers.CharField(source="ward.ward_type", read_only=True)
    bed_type_label = serializers.CharField(source="get_bed_type_display", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    effective_rate = serializers.DecimalField(source="rate", max_digits=10, decimal_places=2, read_only=True)
    occupant = serializers.SerializerMethodField()

    class Meta:
        model = Bed
        fields = ["id", "ward", "ward_name", "ward_type", "number", "bed_type", "bed_type_label", "status", "status_label",
                  "daily_rate", "effective_rate", "features", "is_active", "occupant", "created_at", "updated_at"]
        read_only_fields = ["status", "created_at", "updated_at"]

    def get_occupant(self, bed) -> dict | None:
        occupants = self.context.get("occupants")
        if occupants is not None:
            return occupants.get(bed.pk)
        return None


class BedAssignmentSerializer(serializers.ModelSerializer):
    bed_label = serializers.CharField(source="bed.__str__", read_only=True)
    ward_name = serializers.CharField(source="bed.ward.name", read_only=True)
    reason_label = serializers.CharField(source="get_reason_display", read_only=True)
    moved_by_name = serializers.CharField(source="moved_by.full_name", read_only=True, default="")

    class Meta:
        model = BedAssignment
        fields = ["id", "bed", "bed_label", "ward_name", "started_at", "ended_at", "nights", "daily_rate", "reason",
                  "reason_label", "notes", "moved_by_name"]


class AdmissionSerializer(serializers.ModelSerializer):
    patient_info = PatientMiniSerializer(source="patient", read_only=True)
    doctor_info = DoctorMiniSerializer(source="doctor", read_only=True)
    department_name = serializers.CharField(source="department.name", read_only=True, default="")
    bed_label = serializers.SerializerMethodField()
    ward_name = serializers.CharField(source="current_bed.ward.name", read_only=True, default="")
    is_icu = serializers.SerializerMethodField()
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    type_label = serializers.CharField(source="get_admission_type_display", read_only=True)
    discharge_type_label = serializers.CharField(source="get_discharge_type_display", read_only=True)
    length_of_stay_days = serializers.IntegerField(read_only=True)
    created_by_name = serializers.CharField(source="created_by.full_name", read_only=True, default="")
    discharged_by_name = serializers.CharField(source="discharged_by.full_name", read_only=True, default="")

    class Meta:
        model = Admission
        fields = [
            "id", "admission_no", "patient", "patient_info", "doctor", "doctor_info", "department", "department_name",
            "admission_type", "type_label", "status", "status_label", "admitted_at", "expected_discharge",
            "reason", "diagnosis", "guardian_name", "guardian_phone", "guardian_relation", "notes",
            "current_bed", "bed_label", "ward_name", "is_icu", "length_of_stay_days",
            "discharged_at", "discharge_type", "discharge_type_label", "final_diagnosis", "discharge_summary",
            "discharge_instructions", "follow_up_date", "created_by_name", "discharged_by_name", "created_at", "updated_at",
        ]
        # Status, bed and discharge fields change only through the admit / transfer / discharge actions.
        read_only_fields = ["admission_no", "patient", "status", "admitted_at", "current_bed", "discharged_at",
                            "discharge_type", "created_at", "updated_at"]

    def get_bed_label(self, obj) -> str:
        return f"{obj.current_bed.ward.name} · {obj.current_bed.number}" if obj.current_bed_id else ""

    def get_is_icu(self, obj) -> bool:
        return bool(obj.current_bed_id and obj.current_bed.ward.is_icu)


class QuickPatientSerializer(serializers.Serializer):
    """Minimal registration for an emergency admission when the patient isn't on file yet."""

    first_name = serializers.CharField(max_length=100)
    last_name = serializers.CharField(max_length=100, required=False, allow_blank=True)
    gender = serializers.ChoiceField(choices=["male", "female", "other", ""], required=False, allow_blank=True)
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    age_years = serializers.IntegerField(required=False, min_value=0, max_value=130, allow_null=True)


class AdmitSerializer(serializers.Serializer):
    patient = serializers.PrimaryKeyRelatedField(queryset=Patient.objects.all(), required=False, allow_null=True)
    new_patient = QuickPatientSerializer(required=False)
    doctor = serializers.PrimaryKeyRelatedField(queryset=Doctor.objects.all())
    bed = serializers.PrimaryKeyRelatedField(queryset=Bed.objects.all())
    admission_type = serializers.ChoiceField(choices=Admission.Type.choices, default=Admission.Type.PLANNED)
    admitted_at = serializers.DateTimeField(required=False)
    expected_discharge = serializers.DateField(required=False, allow_null=True)
    reason = serializers.CharField(max_length=255)
    diagnosis = serializers.CharField(required=False, allow_blank=True)
    guardian_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    guardian_phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    guardian_relation = serializers.CharField(max_length=50, required=False, allow_blank=True)
    notes = serializers.CharField(required=False, allow_blank=True)

    def validate(self, attrs):
        if not attrs.get("patient") and not attrs.get("new_patient"):
            raise serializers.ValidationError({"patient": "Choose a patient or register a new one."})
        if attrs.get("admitted_at") and attrs["admitted_at"] > timezone.now() + timedelta(minutes=5):
            raise serializers.ValidationError({"admitted_at": "Admission time can't be in the future."})
        exp = attrs.get("expected_discharge")
        if exp and exp < timezone.localdate():
            raise serializers.ValidationError({"expected_discharge": "Expected discharge can't be in the past."})
        return attrs


class TransferSerializer(serializers.Serializer):
    bed = serializers.PrimaryKeyRelatedField(queryset=Bed.objects.all())
    notes = serializers.CharField(max_length=255, required=False, allow_blank=True)


class DischargeSerializer(serializers.Serializer):
    discharge_type = serializers.ChoiceField(choices=Admission.DischargeType.choices)
    discharged_at = serializers.DateTimeField(required=False)
    final_diagnosis = serializers.CharField(required=False, allow_blank=True)
    discharge_summary = serializers.CharField(required=False, allow_blank=True)
    discharge_instructions = serializers.CharField(required=False, allow_blank=True)
    follow_up_date = serializers.DateField(required=False, allow_null=True)
