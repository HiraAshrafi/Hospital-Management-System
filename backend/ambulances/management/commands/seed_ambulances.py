import random
from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import User
from ambulances.models import Ambulance, AmbulanceTrip
from ambulances.pricing import DEFAULT_RATES, quote_fare, road_km, straight_km
from ambulances.services import create_trip, record_location
from hospitals.models import Hospital

from ._demo_places import FIRST, LAST, PICKUPS, phone

DHAKA = (23.8103, 90.4125)
DRIVERS = ["Abdul Malek", "Md. Sohag", "Jahangir Alam", "Rafiqul Islam", "Shamim Hossain", "Babul Mia",
           "Anwar Hossain", "Md. Liton", "Kamrul Hasan", "Nurul Amin", "Mizanur Rahman", "Faruk Ahmed"]
TYPES = ["basic"] * 5 + ["als"] * 4 + ["icu"] * 2 + ["freezer"]


def between(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


class Command(BaseCommand):
    help = "Create demo ambulances, drivers and trips around Dhaka (needs seed_map first). Safe to rerun."

    def handle(self, *args, **opts):
        if Ambulance.objects.exists():
            self.stdout.write("Ambulances already exist; nothing to seed.")
            return
        hospitals = [h for h in Hospital.objects.filter(latitude__isnull=False, is_active=True)
                     if straight_km(h.latitude, h.longitude, *DHAKA) <= 30]
        if not hospitals:
            self.stdout.write("No Dhaka hospitals with a map location; run seed_map first.")
            return
        rng = random.Random(7)
        admin = User.objects.filter(is_superuser=True).order_by("id").first()
        now = timezone.now()

        ambulances = []
        for i, (driver, kind) in enumerate(zip(DRIVERS, TYPES)):
            base, per_km, minimum = DEFAULT_RATES[kind]
            home = rng.choice(hospitals)
            amb = Ambulance.objects.create(
                vehicle_no=f"Dhaka Metro-Cha {rng.randint(11, 79)}-{rng.randint(1000, 9999)}", type=kind,
                driver_name=driver, driver_phone=phone(rng), driver_license=f"DK{rng.randint(1000000, 9999999)}",
                base_hospital=home, base_fare=base, per_km_rate=per_km, min_fare=minimum,
            )
            if i >= len(DRIVERS) - 2:  # two vehicles off the road
                amb.status = Ambulance.Status.MAINTENANCE if i == len(DRIVERS) - 1 else Ambulance.Status.OFFLINE
                amb.save(update_fields=["status"])
                record_location(amb, float(home.latitude) + rng.uniform(-.002, .002), float(home.longitude) + rng.uniform(-.002, .002),
                                0, at=now - timedelta(hours=rng.randint(3, 20)))
            else:
                record_location(amb, float(home.latitude) + rng.uniform(-.003, .003), float(home.longitude) + rng.uniform(-.003, .003), 0)
            ambulances.append(amb)
        self.stdout.write(self.style.SUCCESS(f"Ambulances: {len(ambulances)}"))

        def nearest_hospital(lat, lng):
            return min(hospitals, key=lambda h: straight_km(lat, lng, h.latitude, h.longitude))

        # Trip history for the last 7 days (completed, a few cancelled) — written directly with past times.
        history = 0
        for day in range(7, -1, -1):
            for _ in range(rng.randint(5, 9) if day else 7):
                amb = rng.choice(ambulances[:10])
                label, plat, plng = rng.choice(PICKUPS)
                dest = nearest_hospital(plat, plng) if rng.random() < .7 else rng.choice(hospitals)
                km = road_km(plat, plng, dest.latitude, dest.longitude)
                hours_ago = rng.uniform(0.5, 9) if day == 0 else rng.uniform(0, 24)
                created = now - timedelta(days=day, hours=hours_ago)
                fare = quote_fare(amb, km, at=created)
                cancelled = rng.random() < .1
                AmbulanceTrip.objects.create(
                    ambulance=amb, patient_name=f"{rng.choice(FIRST)} {rng.choice(LAST)}", contact_phone=phone(rng),
                    pickup_address=label, pickup_lat=plat, pickup_lng=plng, destination_hospital=dest,
                    destination_address=dest.name, destination_lat=dest.latitude, destination_lng=dest.longitude,
                    distance_km=Decimal(str(km)), estimated_fare=Decimal(str(fare["total"])), fare_breakdown=fare,
                    final_fare=None if cancelled else Decimal(str(fare["total"])),
                    status=AmbulanceTrip.Status.CANCELLED if cancelled else AmbulanceTrip.Status.COMPLETED,
                    created_at=created, picked_up_at=None if cancelled else created + timedelta(minutes=rng.randint(8, 25)),
                    completed_at=None if cancelled else created + timedelta(minutes=rng.randint(30, 70)),
                    cancelled_at=created + timedelta(minutes=5) if cancelled else None, dispatched_by=admin,
                )
                history += 1
        self.stdout.write(self.style.SUCCESS(f"Past trips: {history}"))

        # Three live trips: two heading to the patient, one with the patient on board.
        for n, amb in enumerate(ambulances[:3]):
            label, plat, plng = PICKUPS[(n * 7) % len(PICKUPS)]
            dest = nearest_hospital(plat, plng)
            trip = create_trip(
                ambulance=amb, patient_name=f"{rng.choice(FIRST)} {rng.choice(LAST)}", contact_phone=phone(rng),
                pickup_address=label, pickup_lat=Decimal(str(plat)), pickup_lng=Decimal(str(plng)),
                destination_hospital=dest, destination_lat=dest.latitude, destination_lng=dest.longitude,
                dispatched_by=admin,
            )
            start = (float(amb.latitude), float(amb.longitude))
            if n < 2:
                pos = between(start, (plat, plng), .45)
            else:
                trip.status, trip.picked_up_at = AmbulanceTrip.Status.PICKED_UP, now - timedelta(minutes=6)
                trip.save(update_fields=["status", "picked_up_at"])
                pos = between((plat, plng), (float(dest.latitude), float(dest.longitude)), .35)
            record_location(amb, pos[0], pos[1], rng.uniform(20, 35))
        self.stdout.write(self.style.SUCCESS("Live trips: 3 (run simulate_ambulances to watch them move)"))
