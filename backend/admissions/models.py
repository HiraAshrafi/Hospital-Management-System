"""Inpatient care: wards, beds, admissions and each bed stay (for transfers and bed charges)."""
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from core.tenancy import TenantOwnedModel

ICU_WARD_TYPES = ("icu", "ccu", "nicu", "picu", "hdu")


class Ward(TenantOwnedModel):
    class Type(models.TextChoices):
        GENERAL = "general", "General ward"
        SEMI_PRIVATE = "semi_private", "Semi-private"
        PRIVATE = "private", "Private cabin"
        ICU = "icu", "ICU"
        CCU = "ccu", "CCU (cardiac)"
        HDU = "hdu", "HDU (high dependency)"
        NICU = "nicu", "NICU (newborn)"
        PICU = "picu", "PICU (children)"
        MATERNITY = "maternity", "Maternity"
        EMERGENCY = "emergency", "Emergency / observation"
        ISOLATION = "isolation", "Isolation"

    class Gender(models.TextChoices):
        ANY = "any", "Any"
        MALE = "male", "Male only"
        FEMALE = "female", "Female only"

    name = models.CharField(max_length=100)
    code = models.CharField(max_length=20, blank=True)
    ward_type = models.CharField(max_length=20, choices=Type.choices, default=Type.GENERAL)
    department = models.ForeignKey("hms.Department", null=True, blank=True, on_delete=models.SET_NULL, related_name="wards")
    floor = models.CharField(max_length=40, blank=True)
    gender = models.CharField(max_length=10, choices=Gender.choices, default=Gender.ANY)
    daily_rate = models.DecimalField(max_digits=10, decimal_places=2, default=0, help_text="Bed charge per day")
    phone = models.CharField(max_length=30, blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    branch = models.ForeignKey("tenancy.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    tenant_related = ('department', 'branch')

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "name"], name="unique_ward_name_per_tenant"),models.CheckConstraint(condition=Q(daily_rate__gte=0), name="ward_rate_not_negative")]

    def __str__(self):
        return self.name

    @property
    def is_icu(self) -> bool:
        return self.ward_type in ICU_WARD_TYPES


class Bed(TenantOwnedModel):
    class Status(models.TextChoices):
        AVAILABLE = "available", "Available"
        OCCUPIED = "occupied", "Occupied"
        RESERVED = "reserved", "Reserved"
        CLEANING = "cleaning", "Cleaning"
        MAINTENANCE = "maintenance", "Out of service"

    class Type(models.TextChoices):
        STANDARD = "standard", "Standard"
        ICU = "icu", "ICU bed"
        VENTILATOR = "ventilator", "Ventilator"
        OXYGEN = "oxygen", "With oxygen"
        PEDIATRIC = "pediatric", "Pediatric / cot"
        MATERNITY = "maternity", "Maternity"
        ISOLATION = "isolation", "Isolation"

    ward = models.ForeignKey(Ward, on_delete=models.PROTECT, related_name="beds")
    number = models.CharField(max_length=20)
    bed_type = models.CharField(max_length=20, choices=Type.choices, default=Type.STANDARD)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.AVAILABLE, db_index=True)
    daily_rate = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True,
                                     help_text="Leave empty to use the ward's rate")
    features = models.CharField(max_length=255, blank=True, help_text="e.g. Monitor, window side")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    tenant_parent = "ward"

    class Meta:
        ordering = ["ward__name", "number"]
        constraints = [models.UniqueConstraint(fields=["ward", "number"], name="unique_bed_number_per_ward")]

    def __str__(self):
        return f"{self.ward.name} · Bed {self.number}"

    @property
    def rate(self) -> Decimal:
        return self.daily_rate if self.daily_rate is not None else self.ward.daily_rate


class Admission(TenantOwnedModel):
    class Status(models.TextChoices):
        ADMITTED = "admitted", "Admitted"
        DISCHARGED = "discharged", "Discharged"
        DECEASED = "deceased", "Deceased"
        CANCELLED = "cancelled", "Cancelled"

    class Type(models.TextChoices):
        PLANNED = "planned", "Planned"
        EMERGENCY = "emergency", "Emergency"
        TRANSFER_IN = "transfer_in", "Transfer from another hospital"
        DAY_CARE = "day_care", "Day care"
        MATERNITY = "maternity", "Maternity"

    class DischargeType(models.TextChoices):
        RECOVERED = "recovered", "Recovered"
        IMPROVED = "improved", "Improved"
        REFERRED = "referred", "Referred to another hospital"
        LAMA = "lama", "Left against medical advice"
        ABSCONDED = "absconded", "Absconded"
        DECEASED = "deceased", "Deceased"

    admission_no = models.CharField(max_length=20, unique=True, null=True, blank=True, editable=False)
    patient = models.ForeignKey("hms.Patient", on_delete=models.PROTECT, related_name="admissions")
    doctor = models.ForeignKey("hms.Doctor", on_delete=models.PROTECT, related_name="admissions",
                               help_text="Admitting / consultant doctor")
    department = models.ForeignKey("hms.Department", null=True, blank=True, on_delete=models.SET_NULL, related_name="admissions")
    admission_type = models.CharField(max_length=20, choices=Type.choices, default=Type.PLANNED)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ADMITTED, db_index=True)
    admitted_at = models.DateTimeField(default=timezone.now, db_index=True)
    expected_discharge = models.DateField(null=True, blank=True)
    reason = models.CharField("reason / chief complaint", max_length=255)
    diagnosis = models.TextField("provisional diagnosis", blank=True)
    guardian_name = models.CharField(max_length=150, blank=True)
    guardian_phone = models.CharField(max_length=30, blank=True)
    guardian_relation = models.CharField(max_length=50, blank=True)
    notes = models.TextField(blank=True)
    current_bed = models.ForeignKey(Bed, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    discharged_at = models.DateTimeField(null=True, blank=True)
    discharge_type = models.CharField(max_length=20, choices=DischargeType.choices, blank=True)
    final_diagnosis = models.TextField(blank=True)
    discharge_summary = models.TextField(blank=True)
    discharge_instructions = models.TextField(blank=True)
    follow_up_date = models.DateField(null=True, blank=True)

    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    discharged_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    branch = models.ForeignKey("tenancy.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    tenant_parent = "patient"
    tenant_related = ('doctor', 'department', 'current_bed', 'branch')

    class Meta:
        ordering = ["-admitted_at"]
        indexes = [
            models.Index(fields=["status", "-admitted_at"]),
            models.Index(fields=["patient", "-admitted_at"]),
            models.Index(fields=["doctor", "status"]),
        ]
        constraints = [
            # A patient can only be admitted once at a time.
            models.UniqueConstraint(fields=["patient"], condition=Q(status="admitted"), name="one_active_admission_per_patient"),
            models.CheckConstraint(condition=Q(discharged_at__isnull=True) | Q(discharged_at__gte=F("admitted_at")),
                                   name="discharge_after_admission"),
        ]

    def __str__(self):
        return f"{self.admission_no} · {self.patient}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.admission_no:
            self.admission_no = f"ADM{self.admitted_at:%y}{self.pk:06d}"
            super().save(update_fields=["admission_no"])

    @property
    def length_of_stay_days(self) -> int:
        end = self.discharged_at or timezone.now()
        return max(1, (timezone.localtime(end).date() - timezone.localtime(self.admitted_at).date()).days or 1)


class BedAssignment(TenantOwnedModel):
    """One period a patient spent in one bed. The current one has no end."""

    class Reason(models.TextChoices):
        ADMISSION = "admission", "Admission"
        TRANSFER = "transfer", "Transfer"
        ICU_STEP_UP = "icu_step_up", "Moved to ICU"
        ICU_STEP_DOWN = "icu_step_down", "Moved out of ICU"

    admission = models.ForeignKey(Admission, on_delete=models.CASCADE, related_name="bed_assignments")
    bed = models.ForeignKey(Bed, on_delete=models.PROTECT, related_name="assignments")
    started_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)
    daily_rate = models.DecimalField(max_digits=10, decimal_places=2, default=0, help_text="Rate when the stay began")
    reason = models.CharField(max_length=20, choices=Reason.choices, default=Reason.ADMISSION)
    notes = models.CharField(max_length=255, blank=True)
    moved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    tenant_parent = "admission"
    tenant_related = ('bed',)

    class Meta:
        ordering = ["started_at"]
        constraints = [
            # One bed, one patient: the database refuses a second open stay in the same bed.
            models.UniqueConstraint(fields=["bed"], condition=Q(ended_at__isnull=True), name="one_active_patient_per_bed"),
            models.UniqueConstraint(fields=["admission"], condition=Q(ended_at__isnull=True), name="one_current_bed_per_admission"),
            models.CheckConstraint(condition=Q(ended_at__isnull=True) | Q(ended_at__gte=F("started_at")), name="stay_end_after_start"),
        ]

    def __str__(self):
        return f"{self.admission} in {self.bed}"

    @property
    def nights(self) -> int:
        """Nights spent in this bed (a move-day is billed once, to the new bed). See services.bed_charges."""
        end = self.ended_at or timezone.now()
        return max(0, (timezone.localtime(end).date() - timezone.localtime(self.started_at).date()).days)
