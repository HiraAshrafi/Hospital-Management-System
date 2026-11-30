import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone
from core.tenancy import TenantOwnedModel

from hospitals.models import Hospital


def new_tracking_token():
    return secrets.token_urlsafe(24)


class Ambulance(TenantOwnedModel):
    class Type(models.TextChoices):
        BASIC = "basic", "Basic (BLS)"
        ALS = "als", "Advanced (ALS, oxygen)"
        ICU = "icu", "ICU ambulance"
        FREEZER = "freezer", "Freezer van"

    class Status(models.TextChoices):
        AVAILABLE = "available", "Available"
        ON_TRIP = "on_trip", "On trip"
        OFFLINE = "offline", "Off duty"
        MAINTENANCE = "maintenance", "Maintenance"

    vehicle_no = models.CharField("vehicle number", max_length=30, unique=True)
    type = models.CharField(max_length=10, choices=Type.choices, default=Type.BASIC)
    driver_name = models.CharField(max_length=120)
    driver_phone = models.CharField(max_length=30, blank=True)
    driver_license = models.CharField(max_length=50, blank=True)
    base_hospital = models.ForeignKey(
        Hospital, null=True, blank=True, on_delete=models.SET_NULL, related_name="ambulances",
    )

    # Fare = base_fare + per_km_rate × road km, never below min_fare (see pricing.py).
    base_fare = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    per_km_rate = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    min_fare = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    status = models.CharField(max_length=12, choices=Status.choices, default=Status.AVAILABLE)

    # Last reported position from the driver's device.
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    speed_kmh = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)

    # Secret the driver's phone / GPS device sends with each location update.
    tracking_token = models.CharField(max_length=64, unique=True, default=new_tracking_token, editable=False)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    branch = models.ForeignKey("tenancy.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    tenant_related = ('branch',)

    class Meta:
        ordering = ["vehicle_no"]
        indexes = [models.Index(fields=["status"])]

    def __str__(self):
        return f"{self.vehicle_no} ({self.driver_name})"


class AmbulanceTrip(TenantOwnedModel):
    class Status(models.TextChoices):
        DISPATCHED = "dispatched", "Heading to pickup"
        PICKED_UP = "picked_up", "Patient on board"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    ACTIVE = [Status.DISPATCHED, Status.PICKED_UP]

    # PROTECT: trip history keeps an ambulance from being deleted (set it off duty instead).
    ambulance = models.ForeignKey(Ambulance, on_delete=models.PROTECT, related_name="trips")
    patient = models.ForeignKey(
        "hms.Patient", null=True, blank=True, on_delete=models.SET_NULL, related_name="ambulance_trips",
    )
    patient_name = models.CharField(max_length=150)
    contact_phone = models.CharField(max_length=30)

    pickup_address = models.CharField(max_length=255, blank=True)
    pickup_lat = models.DecimalField(max_digits=9, decimal_places=6)
    pickup_lng = models.DecimalField(max_digits=9, decimal_places=6)
    destination_hospital = models.ForeignKey(
        Hospital, null=True, blank=True, on_delete=models.SET_NULL, related_name="incoming_ambulance_trips",
    )
    destination_address = models.CharField(max_length=255, blank=True)
    destination_lat = models.DecimalField(max_digits=9, decimal_places=6)
    destination_lng = models.DecimalField(max_digits=9, decimal_places=6)

    distance_km = models.DecimalField(max_digits=7, decimal_places=2)
    estimated_fare = models.DecimalField(max_digits=10, decimal_places=2)
    fare_breakdown = models.JSONField(default=dict, blank=True)
    final_fare = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)

    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DISPATCHED)
    notes = models.TextField(blank=True)
    dispatched_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    # App user who requested the ambulance from the mobile app (empty for trips dispatched by staff).
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="ambulance_requests",
    )
    created_at = models.DateTimeField(default=timezone.now)
    picked_up_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    tenant_parent = "ambulance"
    tenant_related = ('patient',)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "-created_at"])]

    def __str__(self):
        return f"Trip #{self.pk} · {self.ambulance.vehicle_no} · {self.patient_name}"


class LocationPing(TenantOwnedModel):
    """Position history, used to draw the route an ambulance has driven."""

    ambulance = models.ForeignKey(Ambulance, on_delete=models.CASCADE, related_name="pings")
    latitude = models.DecimalField(max_digits=9, decimal_places=6)
    longitude = models.DecimalField(max_digits=9, decimal_places=6)
    speed_kmh = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    recorded_at = models.DateTimeField(default=timezone.now)

    tenant_parent = "ambulance"

    class Meta:
        ordering = ["-recorded_at"]
        indexes = [models.Index(fields=["ambulance", "-recorded_at"])]
