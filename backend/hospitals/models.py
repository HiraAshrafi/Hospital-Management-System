from django.conf import settings
from django.db import models


class Hospital(models.Model):
    class Type(models.TextChoices):
        GENERAL = "general", "General"
        SPECIALTY = "specialty", "Specialty"
        TEACHING = "teaching", "Teaching"
        CHILDREN = "children", "Children's"
        MATERNITY = "maternity", "Maternity"
        PSYCHIATRIC = "psychiatric", "Psychiatric"
        CLINIC = "clinic", "Clinic"
        OTHER = "other", "Other"

    name = models.CharField(max_length=200)
    hospital_type = models.CharField(max_length=20, choices=Type.choices, default=Type.GENERAL)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)

    street = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    country = models.CharField(max_length=100, blank=True)

    website = models.URLField(max_length=500, blank=True)
    facebook = models.URLField(max_length=500, blank=True)
    twitter = models.URLField("twitter / X", max_length=500, blank=True)
    instagram = models.URLField(max_length=500, blank=True)
    other_platform = models.CharField(max_length=20, blank=True)
    other_link = models.URLField(max_length=500, blank=True)

    services = models.JSONField(default=list, blank=True)
    specialties = models.JSONField(default=list, blank=True)
    emergency_available = models.BooleanField(default=False)
    bed_capacity = models.PositiveIntegerField(null=True, blank=True)
    operating_hours = models.CharField(max_length=200, blank=True)
    # Map position (WGS84). Empty = not shown on the map.
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)

    is_active = models.BooleanField("visible in directory", default=True)
    manager = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="managed_hospitals",
    )
    manager_assigned_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_hospitals",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "hospitals_hospital"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["name"], name="masjids_mas_name_02423c_idx"),
            models.Index(fields=["city"], name="masjids_mas_city_dc8e12_idx"),
            models.Index(fields=["country"], name="masjids_mas_country_3c07f7_idx"),
        ]

    def __str__(self):
        return self.name

    @property
    def address(self):
        return ", ".join(part for part in (self.street, self.city, self.state, self.country) if part)


class HospitalRequest(models.Model):
    class Type(models.TextChoices):
        MANAGER = "manager", "Manager request"
        NEW_HOSPITAL = "new_hospital", "New hospital"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    hospital = models.ForeignKey(Hospital, on_delete=models.CASCADE, related_name="requests")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="hospital_requests",
    )
    type = models.CharField(max_length=20, choices=Type.choices, default=Type.MANAGER)
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    admin_note = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reviewed_hospital_requests",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "hospitals_hospitalrequest"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "-created_at"], name="masjids_mas_status_4841cd_idx")]

    def __str__(self):
        return f"{self.claimant_name} → {self.hospital}"

    @property
    def claimant_name(self):
        return f"{self.first_name} {self.last_name}".strip()
