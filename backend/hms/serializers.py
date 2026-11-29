from datetime import datetime, timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import serializers

from core.permissions import has_perm_code
from hospitals.serializers import validate_coordinates

from .models import (
    WEEKDAY_BY_INDEX, Appointment, Department, Doctor, DoctorLeave, DoctorSchedule, MedicalCondition, MedicalHistoryEntry, Patient,
    PatientAllergy, PatientDocument, Weekday,
)

WEEKDAY_ORDER = [w.value for w in Weekday]
SENSITIVE_PATIENT_FIELDS = ("allergies", "medical_notes", "allergy_list", "active_conditions")


def _can(context, code):
    request = context.get("request")
    return bool(request and has_perm_code(request.user, code))


# ============================================================================ mini serializers
class DoctorMiniSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)
    department_name = serializers.CharField(source="department.name", read_only=True, default="")

    class Meta:
        model = Doctor
        fields = ["id", "full_name", "specialization", "department", "department_name", "gender"]


class PatientMiniSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)
    age = serializers.IntegerField(read_only=True)

    class Meta:
        model = Patient
        fields = ["id", "mrn", "full_name", "gender", "age", "phone", "blood_group"]


# ============================================================================ departments
class DepartmentSerializer(serializers.ModelSerializer):
    head_info = DoctorMiniSerializer(source="head", read_only=True)
    doctor_count = serializers.SerializerMethodField()

    class Meta:
        model = Department
        fields = ["id", "name", "code", "description", "location", "phone", "head", "head_info",
                  "is_active", "doctor_count", "created_at", "updated_at"]
        read_only_fields = ["created_at", "updated_at"]

    def get_doctor_count(self, obj) -> int:
        return getattr(obj, "doctor_count", 0)

    def validate_head(self, head):
        if head is None:
            return head
        if self.instance is None or head.department_id != self.instance.pk:
            raise serializers.ValidationError("The head must be a doctor in this department.")
        return head


# ============================================================================ doctors
class DoctorScheduleSerializer(serializers.ModelSerializer):
    class Meta:
        model = DoctorSchedule
        fields = ["id", "weekday", "start_time", "end_time", "slot_minutes", "max_patients", "is_active"]
        read_only_fields = ["id"]

    def validate(self, attrs):
        if attrs["end_time"] <= attrs["start_time"]:
            raise serializers.ValidationError({"end_time": "End time must be after start time."})
        slot = attrs.get("slot_minutes", 20)
        if not 5 <= slot <= 240:
            raise serializers.ValidationError({"slot_minutes": "Slot length must be 5–240 minutes."})
        return attrs


class DoctorLeaveSerializer(serializers.ModelSerializer):
    doctor_name = serializers.CharField(source="doctor.full_name", read_only=True)
    affected_appointments = serializers.SerializerMethodField()

    class Meta:
        model = DoctorLeave
        fields = ["id", "doctor", "doctor_name", "start_date", "end_date", "reason", "affected_appointments", "created_at"]
        read_only_fields = ["created_at"]

    def get_affected_appointments(self, obj) -> int:
        return Appointment.objects.filter(doctor=obj.doctor, date__gte=obj.start_date, date__lte=obj.end_date,
                                          status=Appointment.Status.SCHEDULED).count()

    def validate(self, attrs):
        start = attrs.get("start_date", getattr(self.instance, "start_date", None))
        end = attrs.get("end_date", getattr(self.instance, "end_date", None))
        if start and end and end < start:
            raise serializers.ValidationError({"end_date": "End date can't be before start date."})
        doctor = attrs.get("doctor", getattr(self.instance, "doctor", None))
        overlap = DoctorLeave.objects.filter(doctor=doctor, start_date__lte=end, end_date__gte=start)
        if self.instance:
            overlap = overlap.exclude(pk=self.instance.pk)
        if overlap.exists():
            raise serializers.ValidationError({"start_date": "This overlaps another leave for the same doctor."})
        return attrs


class DoctorSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)
    department_name = serializers.CharField(source="department.name", read_only=True, default="")
    upcoming_appointments = serializers.SerializerMethodField()
    schedules = DoctorScheduleSerializer(many=True, required=False)
    user_email = serializers.EmailField(source="user.email", read_only=True, default="")
    on_leave_today = serializers.SerializerMethodField()

    class Meta:
        model = Doctor
        fields = [
            "id", "first_name", "last_name", "full_name", "gender", "email", "phone",
            "department", "department_name", "designation", "specialization", "qualification", "registration_no",
            "chamber", "latitude", "longitude",
            "experience_years", "consultation_fee", "schedules", "available_days", "shift_start", "shift_end",
            "user", "user_email", "on_leave_today",
            "bio", "is_active", "joined_on", "upcoming_appointments", "created_at", "updated_at",
        ]
        # Working days / shift are derived from the weekly schedule (kept for the mobile app and map).
        read_only_fields = ["available_days", "shift_start", "shift_end", "created_at", "updated_at"]

    def get_upcoming_appointments(self, obj) -> int:
        return getattr(obj, "upcoming_appointments", 0)

    def get_on_leave_today(self, obj) -> bool:
        return obj.on_leave(timezone.localdate()) is not None

    def validate_consultation_fee(self, fee):
        if fee < 0:
            raise serializers.ValidationError("Fee cannot be negative.")
        return fee

    def validate_user(self, user):
        if user is None:
            return user
        if not user.is_staff:
            raise serializers.ValidationError("Link a staff account (role Doctor).")
        taken = Doctor.all_objects.filter(user=user)
        if self.instance:
            taken = taken.exclude(pk=self.instance.pk)
        if taken.exists():
            raise serializers.ValidationError("This account is already linked to another doctor.")
        return user

    def validate_schedules(self, rows):
        days = [r["weekday"] for r in rows]
        if len(days) != len(set(days)):
            raise serializers.ValidationError("Each weekday can appear only once.")
        return sorted(rows, key=lambda r: WEEKDAY_ORDER.index(r["weekday"]))

    def validate(self, attrs):
        validate_coordinates(attrs, self.instance)
        return attrs

    def _save_schedules(self, doctor, rows):
        if rows is None:
            return
        doctor.schedules.all().delete()
        DoctorSchedule.objects.bulk_create([DoctorSchedule(doctor=doctor, **r) for r in rows])
        doctor.sync_legacy_schedule()

    @transaction.atomic
    def create(self, validated_data):
        rows = validated_data.pop("schedules", None)
        doctor = super().create(validated_data)
        self._save_schedules(doctor, rows)
        return doctor

    @transaction.atomic
    def update(self, instance, validated_data):
        rows = validated_data.pop("schedules", None)
        doctor = super().update(instance, validated_data)
        self._save_schedules(doctor, rows)
        return doctor


# ============================================================================ patients
class PatientSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)
    age = serializers.IntegerField(read_only=True)
    appointment_count = serializers.SerializerMethodField()
    last_visit = serializers.SerializerMethodField()
    allergy_list = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()

    class Meta:
        model = Patient
        fields = [
            "id", "mrn", "first_name", "last_name", "full_name", "gender", "date_of_birth", "age",
            "blood_group", "phone", "alternate_phone", "email", "address", "city", "national_id",
            "marital_status", "occupation",
            "emergency_contact_name", "emergency_contact_relation", "emergency_contact_phone",
            "allergies", "medical_notes", "allergy_list",
            "is_active", "status", "appointment_count", "last_visit", "deleted_at", "created_at", "updated_at",
        ]
        read_only_fields = ["mrn", "deleted_at", "created_at", "updated_at"]

    def get_fields(self):
        fields = super().get_fields()
        # Medical details only for roles allowed to see them.
        if not _can(self.context, "patients.view_medical"):
            for name in SENSITIVE_PATIENT_FIELDS:
                fields.pop(name, None)
        return fields

    def get_appointment_count(self, obj) -> int:
        return getattr(obj, "appointment_count", 0)

    def get_last_visit(self, obj) -> str | None:
        value = getattr(obj, "last_visit", None)
        return value.isoformat() if value else None

    def get_allergy_list(self, obj) -> list[str]:
        cache = getattr(obj, "_prefetched_objects_cache", {})
        rows = cache["allergy_records"] if "allergy_records" in cache else obj.allergy_records.all()
        return [a.allergen for a in rows]

    def get_status(self, obj) -> str:
        if obj.deleted_at:
            return "archived"
        if getattr(obj, "is_admitted", False):
            return "admitted"
        return "active" if obj.is_active else "inactive"

    def validate_date_of_birth(self, value):
        if value and value > timezone.localdate():
            raise serializers.ValidationError("Date of birth can't be in the future.")
        return value


class PatientAllergySerializer(serializers.ModelSerializer):
    recorded_by_name = serializers.CharField(source="recorded_by.full_name", read_only=True, default="")

    class Meta:
        model = PatientAllergy
        fields = ["id", "patient", "allergen", "reaction", "severity", "notes", "recorded_by_name", "created_at", "updated_at"]
        read_only_fields = ["created_at", "updated_at"]

    def validate(self, attrs):
        patient = attrs.get("patient", getattr(self.instance, "patient", None))
        allergen = attrs.get("allergen", getattr(self.instance, "allergen", "")).strip()
        dupes = PatientAllergy.objects.filter(patient=patient, allergen__iexact=allergen)
        if self.instance:
            dupes = dupes.exclude(pk=self.instance.pk)
        if dupes.exists():
            raise serializers.ValidationError({"allergen": "This allergy is already recorded."})
        attrs["allergen"] = allergen
        return attrs


class MedicalConditionSerializer(serializers.ModelSerializer):
    recorded_by_name = serializers.CharField(source="recorded_by.full_name", read_only=True, default="")

    class Meta:
        model = MedicalCondition
        fields = ["id", "patient", "name", "icd_code", "status", "diagnosed_on", "resolved_on", "notes",
                  "recorded_by_name", "created_at", "updated_at"]
        read_only_fields = ["created_at", "updated_at"]

    def validate(self, attrs):
        start = attrs.get("diagnosed_on", getattr(self.instance, "diagnosed_on", None))
        end = attrs.get("resolved_on", getattr(self.instance, "resolved_on", None))
        if start and end and end < start:
            raise serializers.ValidationError({"resolved_on": "Resolved date can't be before diagnosis."})
        return attrs


class MedicalHistoryEntrySerializer(serializers.ModelSerializer):
    category_label = serializers.CharField(source="get_category_display", read_only=True)
    recorded_by_name = serializers.CharField(source="recorded_by.full_name", read_only=True, default="")

    class Meta:
        model = MedicalHistoryEntry
        fields = ["id", "patient", "category", "category_label", "title", "details", "event_date",
                  "recorded_by_name", "created_at", "updated_at"]
        read_only_fields = ["created_at", "updated_at"]


class PatientDocumentSerializer(serializers.ModelSerializer):
    category_label = serializers.CharField(source="get_category_display", read_only=True)
    uploaded_by_name = serializers.CharField(source="uploaded_by.full_name", read_only=True, default="")
    file = serializers.FileField(write_only=True)
    extension = serializers.SerializerMethodField()

    class Meta:
        model = PatientDocument
        fields = ["id", "patient", "title", "category", "category_label", "file", "original_name", "extension", "size",
                  "notes", "uploaded_by_name", "created_at"]
        read_only_fields = ["original_name", "size", "created_at"]

    def get_extension(self, obj) -> str:
        return obj.file.name.rsplit(".", 1)[-1].lower() if "." in obj.file.name else ""

    def validate_file(self, file):
        from django.core.exceptions import ValidationError as DjangoValidationError

        from core.files import SafeUploadValidator

        try:
            SafeUploadValidator(max_mb=10)(file)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages)
        return file

    def create(self, validated_data):
        file = validated_data["file"]
        validated_data["original_name"] = file.name[:255]
        validated_data["size"] = file.size
        return super().create(validated_data)


# ============================================================================ appointments
def check_slot(doctor, day, time, *, exclude_pk=None):
    """Raise ValidationError if the doctor can't take a scheduled appointment at day/time."""
    name = f"Dr. {doctor.full_name}"
    if doctor.deleted_at or not doctor.is_active:
        raise serializers.ValidationError({"doctor": f"{name} is not taking appointments."})
    leave = doctor.on_leave(day)
    if leave:
        raise serializers.ValidationError(
            {"date": f"{name} is on leave {leave.start_date:%d %b}–{leave.end_date:%d %b}."}
        )
    hours = doctor.hours_on(day)
    if hours is None:
        raise serializers.ValidationError({"date": f"{name} does not work on {day:%A}s."})
    start, end, slot = hours
    if start and end and not (start <= time < end):
        raise serializers.ValidationError({"time": f"{name} sees patients {start:%H:%M}–{end:%H:%M} on {day:%A}s."})
    taken = Appointment.objects.filter(doctor=doctor, date=day, status=Appointment.Status.SCHEDULED)
    if exclude_pk:
        taken = taken.exclude(pk=exclude_pk)
    if taken.filter(time=time).exists():
        raise serializers.ValidationError({"time": f"{name} already has an appointment at {time:%H:%M}."})
    schedule = next((s for s in doctor._schedules() if s.weekday == WEEKDAY_BY_INDEX[day.weekday()]), None)
    if schedule and schedule.max_patients and taken.count() >= schedule.max_patients:
        raise serializers.ValidationError({"date": f"{name} is fully booked on {day:%d %b} ({schedule.max_patients} patients)."})


class AppointmentSerializer(serializers.ModelSerializer):
    patient_info = PatientMiniSerializer(source="patient", read_only=True)
    doctor_info = DoctorMiniSerializer(source="doctor", read_only=True)
    fee = serializers.DecimalField(max_digits=10, decimal_places=2, required=False, min_value=0)
    cancelled_by_name = serializers.CharField(source="cancelled_by.full_name", read_only=True, default="")

    class Meta:
        model = Appointment
        fields = [
            "id", "patient", "patient_info", "doctor", "doctor_info", "date", "time", "type",
            "reason", "notes", "status", "fee", "reschedule_count", "cancel_reason", "cancelled_at",
            "cancelled_by_name", "created_at", "updated_at",
        ]
        read_only_fields = ["reschedule_count", "cancel_reason", "cancelled_at", "created_at", "updated_at"]
        # The slot check in validate() (and the database constraint) replace DRF's generic unique-together message.
        validators = []

    def validate(self, attrs):
        instance = self.instance
        doctor = attrs.get("doctor", getattr(instance, "doctor", None))
        day = attrs.get("date", getattr(instance, "date", None))
        time = attrs.get("time", getattr(instance, "time", None))
        status = attrs.get("status", getattr(instance, "status", Appointment.Status.SCHEDULED))
        patient = attrs.get("patient", getattr(instance, "patient", None))

        if patient is not None and patient.deleted_at:
            raise serializers.ValidationError({"patient": "This patient record is archived."})

        # Booking rules only apply when the slot itself is being set or moved.
        slot_changed = instance is None or any(
            key in attrs and attrs[key] != getattr(instance, key) for key in ("doctor", "date", "time")
        )
        if slot_changed and status == Appointment.Status.SCHEDULED:
            now = timezone.localtime()
            if day < now.date() or (day == now.date() and time <= now.time().replace(second=0, microsecond=0)):
                raise serializers.ValidationError({"time": "Choose a time in the future."})
            check_slot(doctor, day, time, exclude_pk=getattr(instance, "pk", None))

        if instance is None and "fee" not in attrs:
            attrs["fee"] = doctor.consultation_fee
        return attrs

    def _locked_save(self, save):
        """Serialise bookings per doctor and let the database have the final word on double booking."""
        doctor = self.validated_data.get("doctor", getattr(self.instance, "doctor", None))
        with transaction.atomic():
            Doctor.all_objects.select_for_update().filter(pk=doctor.pk).first()
            data = self.validated_data
            if data.get("status", getattr(self.instance, "status", "scheduled")) == Appointment.Status.SCHEDULED:
                day = data.get("date", getattr(self.instance, "date", None))
                time = data.get("time", getattr(self.instance, "time", None))
                clash = Appointment.objects.filter(doctor=doctor, date=day, time=time, status=Appointment.Status.SCHEDULED)
                if self.instance is not None:
                    clash = clash.exclude(pk=self.instance.pk)
                if clash.exists():
                    raise serializers.ValidationError({"time": "This slot was just taken. Please choose another time."})
            try:
                with transaction.atomic():
                    return save()
            except IntegrityError:
                raise serializers.ValidationError({"time": "This slot was just taken. Please choose another time."})

    def create(self, validated_data):
        return self._locked_save(lambda: super(AppointmentSerializer, self).create(validated_data))

    def update(self, instance, validated_data):
        return self._locked_save(lambda: super(AppointmentSerializer, self).update(instance, validated_data))


class RescheduleSerializer(serializers.Serializer):
    date = serializers.DateField()
    time = serializers.TimeField()
    doctor = serializers.PrimaryKeyRelatedField(queryset=Doctor.objects.all(), required=False)
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True)


class CancelSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True)


def slots_for(doctor, day):
    """Bookable slots for a doctor on a day: [{time, available}], plus why the day is closed if it is."""
    leave = doctor.on_leave(day)
    hours = doctor.hours_on(day)
    if leave:
        return {"works": False, "reason": f"On leave: {leave.reason or 'leave'}", "slot_minutes": None, "slots": []}
    if hours is None or not hours[0] or not hours[1]:
        return {"works": False, "reason": f"Does not work on {day:%A}s", "slot_minutes": None, "slots": []}
    start, end, minutes = hours
    booked = set(Appointment.objects.filter(doctor=doctor, date=day, status=Appointment.Status.SCHEDULED)
                 .values_list("time", flat=True))
    now = timezone.localtime()
    cursor, stop, slots = datetime.combine(day, start), datetime.combine(day, end), []
    while cursor < stop:
        t = cursor.time()
        past = day < now.date() or (day == now.date() and t <= now.time())
        slots.append({"time": t.strftime("%H:%M"), "available": t not in booked and not past, "booked": t in booked})
        cursor += timedelta(minutes=minutes)
    return {"works": True, "reason": "", "slot_minutes": minutes, "slots": slots}
