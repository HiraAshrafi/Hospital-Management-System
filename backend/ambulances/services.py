"""Business rules shared by the API, the device ping endpoint and the simulator."""
import random
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from .models import Ambulance, AmbulanceTrip, LocationPing
from .pricing import SIGNAL_TIMEOUT_SECONDS, quote_fare, road_km

PING_HISTORY = timedelta(hours=6)


class DispatchError(Exception):
    pass


def is_online(ambulance, now=None):
    if not ambulance.last_seen_at:
        return False
    return (now or timezone.now()) - ambulance.last_seen_at <= timedelta(seconds=SIGNAL_TIMEOUT_SECONDS)


def record_location(ambulance, lat, lng, speed_kmh=None, at=None):
    at = at or timezone.now()
    lat, lng = Decimal(str(round(float(lat), 6))), Decimal(str(round(float(lng), 6)))
    speed = Decimal(str(round(float(speed_kmh), 1))) if speed_kmh is not None else None
    Ambulance.objects.filter(pk=ambulance.pk).update(latitude=lat, longitude=lng, speed_kmh=speed, last_seen_at=at)
    ambulance.latitude, ambulance.longitude, ambulance.speed_kmh, ambulance.last_seen_at = lat, lng, speed, at
    LocationPing.objects.create(ambulance=ambulance, latitude=lat, longitude=lng, speed_kmh=speed, recorded_at=at)
    if random.random() < 0.02:  # trim old history now and then
        LocationPing.objects.filter(recorded_at__lt=at - PING_HISTORY).delete()


@transaction.atomic
def create_trip(*, ambulance, patient_name, contact_phone, pickup_lat, pickup_lng, destination_lat, destination_lng,
                pickup_address="", destination_hospital=None, destination_address="", patient=None, notes="",
                dispatched_by=None, requested_by=None):
    # Lock the ambulance so two dispatchers can't assign it at the same moment.
    ambulance = Ambulance.objects.select_for_update().get(pk=ambulance.pk)
    if ambulance.status != Ambulance.Status.AVAILABLE:
        raise DispatchError(f"{ambulance.vehicle_no} is not available ({ambulance.get_status_display().lower()}).")

    km = road_km(pickup_lat, pickup_lng, destination_lat, destination_lng)
    breakdown = quote_fare(ambulance, km)
    trip = AmbulanceTrip.objects.create(
        ambulance=ambulance, patient=patient, patient_name=patient_name, contact_phone=contact_phone,
        pickup_address=pickup_address, pickup_lat=pickup_lat, pickup_lng=pickup_lng,
        destination_hospital=destination_hospital,
        destination_address=destination_address or (destination_hospital.name if destination_hospital else ""),
        destination_lat=destination_lat, destination_lng=destination_lng,
        distance_km=Decimal(str(km)), estimated_fare=Decimal(str(breakdown["total"])), fare_breakdown=breakdown,
        notes=notes, dispatched_by=dispatched_by, requested_by=requested_by,
    )
    ambulance.status = Ambulance.Status.ON_TRIP
    ambulance.save(update_fields=["status", "updated_at"])
    return trip


@transaction.atomic
def advance_trip(trip, final_fare=None):
    """Heading to pickup → patient on board → completed."""
    trip = AmbulanceTrip.objects.select_for_update().select_related("ambulance").get(pk=trip.pk)
    now = timezone.now()
    if trip.status == AmbulanceTrip.Status.DISPATCHED:
        trip.status, trip.picked_up_at = AmbulanceTrip.Status.PICKED_UP, now
    elif trip.status == AmbulanceTrip.Status.PICKED_UP:
        trip.status, trip.completed_at = AmbulanceTrip.Status.COMPLETED, now
        trip.final_fare = Decimal(str(final_fare)) if final_fare is not None else trip.estimated_fare
        _release(trip.ambulance)
    else:
        raise DispatchError(f"This trip is already {trip.get_status_display().lower()}.")
    trip.save()
    return trip


@transaction.atomic
def cancel_trip(trip):
    trip = AmbulanceTrip.objects.select_for_update().select_related("ambulance").get(pk=trip.pk)
    if trip.status not in AmbulanceTrip.ACTIVE:
        raise DispatchError(f"This trip is already {trip.get_status_display().lower()}.")
    trip.status, trip.cancelled_at = AmbulanceTrip.Status.CANCELLED, timezone.now()
    trip.save()
    _release(trip.ambulance)
    return trip


def _release(ambulance):
    # Back to the pool, unless someone took it off duty in the meantime.
    if ambulance.status == Ambulance.Status.ON_TRIP:
        ambulance.status = Ambulance.Status.AVAILABLE
        ambulance.save(update_fields=["status", "updated_at"])
