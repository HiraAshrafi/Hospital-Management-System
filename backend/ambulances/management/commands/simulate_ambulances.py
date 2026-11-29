import math
import random
import time
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.utils import timezone

from ambulances.models import Ambulance, AmbulanceTrip, LocationPing
from ambulances.pricing import straight_km
from ambulances.services import PING_HISTORY, DispatchError, advance_trip, create_trip, is_online, record_location
from hospitals.models import Hospital

from ._demo_places import FIRST, LAST, PICKUPS, phone


class Command(BaseCommand):
    help = (
        "Demo stand-in for drivers' GPS devices: moves ambulances on trips toward the pickup and then the hospital, "
        "advances trips on arrival, keeps idle ambulances online, and dispatches new demo trips now and then. "
        "Stop with Ctrl+C. Real devices use POST /api/tracking/ping/ instead."
    )

    def add_arguments(self, parser):
        parser.add_argument("--interval", type=float, default=3, help="Seconds between location updates.")
        parser.add_argument("--speedup", type=float, default=4, help="Drive this many times faster than real traffic.")
        parser.add_argument("--dispatch-every", type=float, default=75, help="Seconds between demo dispatches (0 = off).")
        parser.add_argument("--steps", type=int, default=0, help="Stop after this many updates (0 = run until stopped).")

    def handle(self, *args, **opts):
        interval, speedup = opts["interval"], opts["speedup"]
        rng = random.Random()
        last_dispatch = time.monotonic()
        step = 0
        self.stdout.write(f"Simulating every {interval}s at {speedup}× speed. Ctrl+C to stop.")
        try:
            while True:
                self.tick(rng, interval, speedup)
                if opts["dispatch_every"] and time.monotonic() - last_dispatch >= opts["dispatch_every"]:
                    self.dispatch_demo_trip(rng)
                    last_dispatch = time.monotonic()
                step += 1
                if opts["steps"] and step >= opts["steps"]:
                    break
                time.sleep(interval)
        except KeyboardInterrupt:
            self.stdout.write("Stopped.")

    def tick(self, rng, interval, speedup):
        now = timezone.now()
        for amb in Ambulance.objects.filter(status__in=[Ambulance.Status.AVAILABLE, Ambulance.Status.ON_TRIP]).select_related("base_hospital"):
            if amb.latitude is None:
                if amb.base_hospital and amb.base_hospital.latitude is not None:
                    record_location(amb, amb.base_hospital.latitude, amb.base_hospital.longitude, 0)
                continue
            trip = amb.trips.filter(status__in=AmbulanceTrip.ACTIVE).first()
            if not trip:
                # Idle: a heartbeat every ~20 s keeps it "online" without flooding the history.
                if not amb.last_seen_at or (now - amb.last_seen_at).total_seconds() >= 20:
                    record_location(amb, amb.latitude, amb.longitude, 0)
                continue

            to_pickup = trip.status == AmbulanceTrip.Status.DISPATCHED
            target = (float(trip.pickup_lat), float(trip.pickup_lng)) if to_pickup else (float(trip.destination_lat), float(trip.destination_lng))
            here = (float(amb.latitude), float(amb.longitude))
            remaining = straight_km(*here, *target)
            speed = rng.uniform(18, 40)  # what the dashboard shows
            step_km = speed * speedup * interval / 3600
            if remaining <= max(step_km, 0.03):
                record_location(amb, *target, 0)
                trip = advance_trip(trip)
                self.stdout.write(f"{amb.vehicle_no}: {trip.get_status_display().lower()}")
                continue
            frac = step_km / remaining
            # Small sideways wobble so the route doesn't look ruler-straight.
            wobble = rng.uniform(-0.15, 0.15) * step_km / 111
            angle = math.atan2(target[0] - here[0], target[1] - here[1]) + math.pi / 2
            lat = here[0] + (target[0] - here[0]) * frac + wobble * math.sin(angle)
            lng = here[1] + (target[1] - here[1]) * frac + wobble * math.cos(angle)
            record_location(amb, lat, lng, speed)

        if rng.random() < interval / 60:  # about once a minute
            LocationPing.objects.filter(recorded_at__lt=now - PING_HISTORY).delete()

    def dispatch_demo_trip(self, rng):
        now = timezone.now()
        free = [a for a in Ambulance.objects.filter(status=Ambulance.Status.AVAILABLE, latitude__isnull=False) if is_online(a, now)]
        hospitals = list(Hospital.objects.filter(latitude__isnull=False, is_active=True, emergency_available=True))
        if not free or not hospitals:
            return
        label, plat, plng = rng.choice(PICKUPS)
        amb = min(free, key=lambda a: straight_km(a.latitude, a.longitude, plat, plng))  # nearest free ambulance
        dest = min(hospitals, key=lambda h: straight_km(plat, plng, h.latitude, h.longitude))
        try:
            create_trip(
                ambulance=amb, patient_name=f"{rng.choice(FIRST)} {rng.choice(LAST)}", contact_phone=phone(rng),
                pickup_address=label, pickup_lat=Decimal(str(plat)), pickup_lng=Decimal(str(plng)),
                destination_hospital=dest, destination_lat=dest.latitude, destination_lng=dest.longitude,
                notes="Demo dispatch by simulator",
            )
            self.stdout.write(f"Demo dispatch: {amb.vehicle_no} → {label}")
        except DispatchError:
            pass
