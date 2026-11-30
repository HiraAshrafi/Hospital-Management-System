from datetime import date

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from core.tenancy import TenantOwnedModel

from core.files import RandomFilename, SafeUploadValidator, private_storage
from core.models import SoftDeleteModel


class Gender(models.TextChoices):
    MALE = "male", "Male"
    FEMALE = "female", "Female"
    OTHER = "other", "Other"


class Weekday(models.TextChoices):
    SAT = "sat", "Sat"
    SUN = "sun", "Sun"
    MON = "mon", "Mon"
    TUE = "tue", "Tue"
    WED = "wed", "Wed"
    THU = "thu", "Thu"
    FRI = "fri", "Fri"


# date.weekday(): Monday == 0
WEEKDAY_BY_INDEX = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class Department(TenantOwnedModel):
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=20, blank=True)
    description = models.TextField(blank=True)
    location = models.CharField(max_length=120, blank=True, help_text="e.g. Block A, 2nd floor")
    phone = models.CharField(max_length=30, blank=True)
    head = models.ForeignKey(
        "Doctor", null=True, blank=True, on_delete=models.SET_NULL, related_name="headed_departments",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    tenant_related = ('head',)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["tenant", "name"], name="unique_department_name_per_tenant")]

    def __str__(self):
        return self.name


class Doctor(TenantOwnedModel, SoftDeleteModel):
    # Login account for this doctor (role "Doctor"), so they can see their own appointments and patients.
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="doctor_profile",
    )
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100, blank=True)
    gender = models.CharField(max_length=10, choices=Gender.choices, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    department = models.ForeignKey(
        Department, null=True, blank=True, on_delete=models.SET_NULL, related_name="doctors",
    )
    designation = models.CharField(max_length=80, blank=True, help_text="e.g. Professor, Senior Consultant")
    specialization = models.CharField(max_length=120, blank=True)
    qualification = models.CharField(max_length=200, blank=True)
    chamber = models.CharField("chamber / practice location", max_length=255, blank=True)
    # Map position of the chamber (WGS84). Empty = not shown on the map.
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    registration_no = models.CharField("medical registration no.", max_length=50, blank=True)
    experience_years = models.PositiveSmallIntegerField(default=0)
    consultation_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    available_days = models.JSONField(default=list, blank=True, help_text='e.g. ["sat", "sun", "mon"]')
    shift_start = models.TimeField(null=True, blank=True)
    shift_end = models.TimeField(null=True, blank=True)
    bio = models.TextField(blank=True)
    is_active = models.BooleanField("available for appointments", default=True)
    joined_on = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    tenant_related = ('department',)

    class Meta(SoftDeleteModel.Meta):
        ordering = ["first_name", "last_name"]

    def __str__(self):
        return f"Dr. {self.full_name}"

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    # ---- availability -----------------------------------------------------------------------------------------
    def _schedules(self):
        cache = getattr(self, "_prefetched_objects_cache", {})
        rows = cache["schedules"] if "schedules" in cache else self.schedules.all()
        return [r for r in rows if r.is_active]

    def on_leave(self, day: date) -> "DoctorLeave | None":
        return self.leaves.filter(start_date__lte=day, end_date__gte=day).first()

    def hours_on(self, day: date):
        """(start, end, slot_minutes) the doctor sees patients on `day`, or None. Leave is not considered here."""
        weekday = WEEKDAY_BY_INDEX[day.weekday()]
        schedules = self._schedules()
        if schedules:
            row = next((r for r in schedules if r.weekday == weekday), None)
            return (row.start_time, row.end_time, row.slot_minutes) if row else None
        # Older records without a weekly schedule: working days + one shift.
        if self.available_days and weekday not in self.available_days:
            return None
        return (self.shift_start, self.shift_end, DEFAULT_SLOT_MINUTES)

    def works_on(self, day: date) -> bool:
        return self.hours_on(day) is not None

    def sync_legacy_schedule(self):
        """Keep available_days / shift_start / shift_end (used by the mobile app and map) in step with schedules."""
        rows = [r for r in self.schedules.all() if r.is_active]
        if rows:
            order = [w.value for w in Weekday]
            self.available_days = sorted({r.weekday for r in rows}, key=order.index)
            self.shift_start = min(r.start_time for r in rows)
            self.shift_end = max(r.end_time for r in rows)
        else:
            self.available_days, self.shift_start, self.shift_end = [], None, None
        self.save(update_fields=["available_days", "shift_start", "shift_end", "updated_at"])


DEFAULT_SLOT_MINUTES = 20


class DoctorSchedule(TenantOwnedModel):
    """One weekday the doctor sees patients, with its own hours and slot length."""

    doctor = models.ForeignKey(Doctor, on_delete=models.CASCADE, related_name="schedules")
    weekday = models.CharField(max_length=3, choices=Weekday.choices)
    start_time = models.TimeField()
    end_time = models.TimeField()
    slot_minutes = models.PositiveSmallIntegerField(default=DEFAULT_SLOT_MINUTES)
    max_patients = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Empty = as many as fit")
    is_active = models.BooleanField(default=True)

    branch = models.ForeignKey("tenancy.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    tenant_parent = "doctor"
    tenant_related = ('branch',)

    class Meta:
        ordering = ["doctor", "weekday"]
        constraints = [
            models.UniqueConstraint(fields=["doctor", "weekday"], name="unique_doctor_weekday"),
            models.CheckConstraint(condition=Q(end_time__gt=F("start_time")), name="schedule_end_after_start"),
            models.CheckConstraint(condition=Q(slot_minutes__gte=5) & Q(slot_minutes__lte=240), name="schedule_slot_range"),
        ]

    def __str__(self):
        return f"{self.doctor} {self.weekday} {self.start_time:%H:%M}-{self.end_time:%H:%M}"


class DoctorLeave(TenantOwnedModel):
    doctor = models.ForeignKey(Doctor, on_delete=models.CASCADE, related_name="leaves")
    start_date = models.DateField()
    end_date = models.DateField()
    reason = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    tenant_parent = "doctor"

    class Meta:
        ordering = ["-start_date"]
        indexes = [models.Index(fields=["doctor", "start_date", "end_date"])]
        constraints = [models.CheckConstraint(condition=Q(end_date__gte=F("start_date")), name="leave_end_after_start")]

    def __str__(self):
        return f"{self.doctor} on leave {self.start_date}–{self.end_date}"


class MaritalStatus(models.TextChoices):
    SINGLE = "single", "Single"
    MARRIED = "married", "Married"
    DIVORCED = "divorced", "Divorced"
    WIDOWED = "widowed", "Widowed"


class Patient(TenantOwnedModel, SoftDeleteModel):
    class BloodGroup(models.TextChoices):
        A_POS = "A+", "A+"
        A_NEG = "A-", "A-"
        B_POS = "B+", "B+"
        B_NEG = "B-", "B-"
        AB_POS = "AB+", "AB+"
        AB_NEG = "AB-", "AB-"
        O_POS = "O+", "O+"
        O_NEG = "O-", "O-"

    # Medical record number, e.g. PT000123. Assigned after the first save.
    mrn = models.CharField("patient ID", max_length=20, null=True, blank=True, editable=False)
    # The mobile-app account this record belongs to (created on first booking). Empty for walk-in patients.
    # Mobile-app account of this patient. One record per hospital the person visits.
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="patient_records",
    )
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100, blank=True)
    gender = models.CharField(max_length=10, choices=Gender.choices, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    blood_group = models.CharField(max_length=3, choices=BloodGroup.choices, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    address = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    alternate_phone = models.CharField(max_length=30, blank=True)
    national_id = models.CharField("national ID / birth certificate no.", max_length=30, blank=True)
    marital_status = models.CharField(max_length=20, choices=MaritalStatus.choices, blank=True)
    occupation = models.CharField(max_length=100, blank=True)
    emergency_contact_name = models.CharField(max_length=150, blank=True)
    emergency_contact_relation = models.CharField(max_length=50, blank=True)
    emergency_contact_phone = models.CharField(max_length=30, blank=True)
    # Free-text note as reported by the patient (mobile app). Structured, clinician-entered allergies: PatientAllergy.
    allergies = models.TextField(blank=True)
    medical_notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta(SoftDeleteModel.Meta):
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "mrn"], name="unique_mrn_per_tenant"),
            models.UniqueConstraint(fields=["tenant", "user"], condition=Q(user__isnull=False),
                                    name="one_patient_record_per_user_per_tenant"),
        ]
        indexes = [
            models.Index(fields=["last_name", "first_name"]),
            models.Index(fields=["phone"]),
            models.Index(fields=["national_id"]),
        ]

    def __str__(self):
        return f"{self.full_name} ({self.mrn})"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.mrn:
            self.mrn = f"PT{self.pk:06d}"
            super().save(update_fields=["mrn"])

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def age(self):
        if not self.date_of_birth:
            return None
        today = timezone.localdate()
        dob = self.date_of_birth
        return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


class PatientAllergy(TenantOwnedModel):
    class Severity(models.TextChoices):
        MILD = "mild", "Mild"
        MODERATE = "moderate", "Moderate"
        SEVERE = "severe", "Severe"
        LIFE_THREATENING = "life_threatening", "Life-threatening"

    patient = models.ForeignKey(Patient, on_delete=models.CASCADE, related_name="allergy_records")
    allergen = models.CharField(max_length=120)
    reaction = models.CharField(max_length=255, blank=True)
    severity = models.CharField(max_length=20, choices=Severity.choices, default=Severity.MODERATE)
    notes = models.CharField(max_length=255, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    tenant_parent = "patient"

    class Meta:
        ordering = ["allergen"]
        verbose_name_plural = "patient allergies"
        constraints = [models.UniqueConstraint(fields=["patient", "allergen"], name="unique_patient_allergen")]

    def __str__(self):
        return f"{self.patient}: {self.allergen}"


class MedicalCondition(TenantOwnedModel):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        CHRONIC = "chronic", "Chronic"
        RESOLVED = "resolved", "Resolved"

    patient = models.ForeignKey(Patient, on_delete=models.CASCADE, related_name="conditions")
    name = models.CharField(max_length=150)
    icd_code = models.CharField("ICD-10 code", max_length=10, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    diagnosed_on = models.DateField(null=True, blank=True)
    resolved_on = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    tenant_parent = "patient"

    class Meta:
        ordering = ["status", "-diagnosed_on", "name"]
        indexes = [models.Index(fields=["patient", "status"])]

    def __str__(self):
        return f"{self.patient}: {self.name}"


class MedicalHistoryEntry(TenantOwnedModel):
    class Category(models.TextChoices):
        PAST_ILLNESS = "past_illness", "Past illness"
        SURGERY = "surgery", "Surgery / procedure"
        HOSPITALIZATION = "hospitalization", "Hospitalization"
        FAMILY = "family", "Family history"
        SOCIAL = "social", "Social / lifestyle"
        IMMUNIZATION = "immunization", "Immunization"
        MEDICATION = "medication", "Long-term medication"
        OTHER = "other", "Other"

    patient = models.ForeignKey(Patient, on_delete=models.CASCADE, related_name="history_entries")
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.PAST_ILLNESS)
    title = models.CharField(max_length=150)
    details = models.TextField(blank=True)
    event_date = models.DateField(null=True, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    tenant_parent = "patient"

    class Meta:
        ordering = ["-event_date", "-created_at"]
        verbose_name_plural = "medical history entries"

    def __str__(self):
        return f"{self.patient}: {self.title}"


class PatientDocument(TenantOwnedModel):
    """Scanned reports, IDs, insurance cards… Stored privately; downloaded only through the API."""

    class Category(models.TextChoices):
        REPORT = "report", "Medical report"
        PRESCRIPTION = "prescription", "Prescription"
        IMAGING = "imaging", "Imaging (X-ray, scan)"
        DISCHARGE = "discharge", "Discharge summary"
        ID = "id", "ID document"
        INSURANCE = "insurance", "Insurance"
        CONSENT = "consent", "Consent form"
        OTHER = "other", "Other"

    patient = models.ForeignKey(Patient, on_delete=models.CASCADE, related_name="documents")
    title = models.CharField(max_length=150)
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.REPORT)
    file = models.FileField(storage=private_storage, upload_to=RandomFilename("patient-documents"),
                            validators=[SafeUploadValidator(max_mb=10)])
    original_name = models.CharField(max_length=255, blank=True)
    size = models.PositiveIntegerField(default=0)
    notes = models.CharField(max_length=255, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    tenant_parent = "patient"

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["patient", "-created_at"])]

    def __str__(self):
        return f"{self.patient}: {self.title}"

    def delete(self, *args, **kwargs):
        storage, name = self.file.storage, self.file.name
        result = super().delete(*args, **kwargs)
        if name:
            storage.delete(name)
        return result


class Appointment(TenantOwnedModel):
    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"
        NO_SHOW = "no_show", "No-show"

    class Type(models.TextChoices):
        CONSULTATION = "consultation", "Consultation"
        FOLLOW_UP = "follow_up", "Follow-up"
        CHECKUP = "checkup", "Check-up"
        EMERGENCY = "emergency", "Emergency"

    patient = models.ForeignKey(Patient, on_delete=models.CASCADE, related_name="appointments")
    # PROTECT: a doctor with appointment history is marked unavailable rather than deleted.
    doctor = models.ForeignKey(Doctor, on_delete=models.PROTECT, related_name="appointments")
    date = models.DateField()
    time = models.TimeField()
    type = models.CharField(max_length=20, choices=Type.choices, default=Type.CONSULTATION)
    reason = models.CharField(max_length=255, blank=True)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SCHEDULED)
    fee = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    reschedule_count = models.PositiveSmallIntegerField(default=0)
    cancel_reason = models.CharField(max_length=255, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    reminder_sent_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    branch = models.ForeignKey("tenancy.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    tenant_parent = "patient"
    tenant_related = ('doctor', 'branch')

    class Meta:
        ordering = ["-date", "-time"]
        indexes = [
            models.Index(fields=["date", "time"]),
            models.Index(fields=["doctor", "date"]),
            models.Index(fields=["status", "date"]),
            models.Index(fields=["patient", "-date"]),
        ]
        constraints = [
            # The database itself refuses a second scheduled appointment in the same doctor slot.
            models.UniqueConstraint(
                fields=["doctor", "date", "time"], condition=Q(status="scheduled"), name="unique_scheduled_doctor_slot",
            ),
            models.CheckConstraint(condition=Q(fee__gte=0), name="appointment_fee_not_negative"),
        ]

    def __str__(self):
        return f"{self.patient} with {self.doctor} on {self.date} {self.time:%H:%M}"
