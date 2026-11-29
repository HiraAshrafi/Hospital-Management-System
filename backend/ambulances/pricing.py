"""
Ambulance fare and ETA rules. One place, used by quotes, dispatch and the simulator.

    road km  = straight-line km × ROAD_FACTOR            (Dhaka roads are not straight)
    fare     = base_fare + per_km_rate × road km
    fare     = max(fare, min_fare)
    fare    += NIGHT_SURCHARGE between 22:00 and 06:00 (local time)
    fare     → rounded to the nearest ৳10
    ETA min  = road km ÷ AVG_SPEED_KMH × 60 + DISPATCH_MINUTES
"""
import math
from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone

ROAD_FACTOR = 1.3
AVG_SPEED_KMH = 22
DISPATCH_MINUTES = 2
NIGHT_SURCHARGE = Decimal("0.20")
NIGHT_START_HOUR, NIGHT_END_HOUR = 22, 6
# A device that hasn't reported for this long is shown as "No signal".
SIGNAL_TIMEOUT_SECONDS = 120

# Suggested rates when an ambulance is added: (base fare, per km, minimum fare) in ৳.
DEFAULT_RATES = {
    "basic": (500, 40, 800),
    "als": (1000, 60, 1500),
    "icu": (3000, 120, 5000),
    "freezer": (1500, 50, 2000),
}


def straight_km(lat1, lng1, lat2, lng2):
    """Great-circle distance (haversine)."""
    lat1, lng1, lat2, lng2 = map(float, (lat1, lng1, lat2, lng2))
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(a))


def road_km(lat1, lng1, lat2, lng2):
    return round(straight_km(lat1, lng1, lat2, lng2) * ROAD_FACTOR, 2)


def travel_minutes(km):
    return max(1, round(km / AVG_SPEED_KMH * 60))


def eta_minutes(km):
    return travel_minutes(km) + DISPATCH_MINUTES


def is_night(at=None):
    hour = timezone.localtime(at or timezone.now()).hour
    return hour >= NIGHT_START_HOUR or hour < NIGHT_END_HOUR


def _money(value):
    return float(Decimal(value).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def quote_fare(ambulance, trip_km, at=None):
    """Fare for one ambulance over `trip_km` road km, with the breakdown shown to the admin."""
    km = Decimal(str(trip_km))
    distance_charge = ambulance.per_km_rate * km
    subtotal = ambulance.base_fare + distance_charge
    minimum_applied = subtotal < ambulance.min_fare
    if minimum_applied:
        subtotal = ambulance.min_fare
    night = is_night(at)
    surcharge = subtotal * NIGHT_SURCHARGE if night else Decimal("0")
    total = ((subtotal + surcharge) / 10).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * 10
    return {
        "base_fare": _money(ambulance.base_fare),
        "per_km_rate": _money(ambulance.per_km_rate),
        "distance_km": float(km),
        "distance_charge": _money(distance_charge),
        "minimum_fare": _money(ambulance.min_fare),
        "minimum_applied": minimum_applied,
        "night": night,
        "night_surcharge": _money(surcharge),
        "total": float(total),
    }
