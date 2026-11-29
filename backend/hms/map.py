"""Hospitals and doctors near a point (Dhaka by default) for the admin map."""
import math

from django.db.models import Q
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from hospitals.models import Hospital

from .models import Doctor

DHAKA = {"name": "Dhaka", "lat": 23.8103, "lng": 90.4125}
MAX_RADIUS_KM = 500


def distance_km(lat1, lng1, lat2, lng2):
    """Great-circle distance (haversine)."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _float(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


@extend_schema(summary="Hospitals and doctors near a point", responses=OpenApiTypes.OBJECT, parameters=[
    OpenApiParameter("radius_km", OpenApiTypes.NUMBER), OpenApiParameter("lat", OpenApiTypes.NUMBER), OpenApiParameter("lng", OpenApiTypes.NUMBER),
    OpenApiParameter("search", OpenApiTypes.STR), OpenApiParameter("department", OpenApiTypes.INT)])
class MapPointsView(APIView):
    """
    GET /api/map/?radius_km=25&search=&department=&lat=&lng=
    Returns hospitals and doctors with a map position inside the radius, nearest first.
    """
    rbac_perms = {"read": "dashboard.view"}

    def get(self, request):
        params = request.query_params
        lat = _float(params.get("lat"), DHAKA["lat"])
        lng = _float(params.get("lng"), DHAKA["lng"])
        radius = min(max(_float(params.get("radius_km"), 25), 1), MAX_RADIUS_KM)
        search = params.get("search", "").strip()
        department = params.get("department", "").strip()

        # Bounding box first (cheap, indexed columns), exact distance after.
        dlat = radius / 111.0
        dlng = radius / (111.0 * max(math.cos(math.radians(lat)), 0.01))
        box = Q(latitude__gte=lat - dlat, latitude__lte=lat + dlat,
                longitude__gte=lng - dlng, longitude__lte=lng + dlng)

        hospitals = Hospital.objects.filter(box)
        doctors = Doctor.objects.filter(box).select_related("department")
        if search:
            hospitals = hospitals.filter(
                Q(name__icontains=search) | Q(street__icontains=search) | Q(city__icontains=search)
                | Q(specialties__icontains=search)
            )
            doctors = doctors.filter(
                Q(first_name__icontains=search) | Q(last_name__icontains=search)
                | Q(specialization__icontains=search) | Q(designation__icontains=search)
                | Q(chamber__icontains=search) | Q(department__name__icontains=search)
            )
        if department.isdigit():
            doctors = doctors.filter(department_id=int(department))

        def within(items, build):
            rows = []
            for item in items:
                d = distance_km(lat, lng, float(item.latitude), float(item.longitude))
                if d <= radius:
                    rows.append({**build(item), "latitude": float(item.latitude),
                                 "longitude": float(item.longitude), "distance_km": round(d, 2)})
            return sorted(rows, key=lambda r: r["distance_km"])

        hospital_rows = within(hospitals, lambda h: {
            "id": h.pk, "name": h.name, "hospital_type": h.hospital_type, "phone": h.phone, "email": h.email,
            "address": h.address, "emergency_available": h.emergency_available, "bed_capacity": h.bed_capacity,
            "operating_hours": h.operating_hours, "specialties": h.specialties, "is_active": h.is_active,
        })
        doctor_rows = within(doctors, lambda d: {
            "id": d.pk, "full_name": d.full_name, "designation": d.designation, "specialization": d.specialization,
            "qualification": d.qualification, "department_name": d.department.name if d.department else "",
            "phone": d.phone, "email": d.email, "chamber": d.chamber, "available_days": d.available_days,
            "shift_start": d.shift_start.strftime("%H:%M") if d.shift_start else None,
            "shift_end": d.shift_end.strftime("%H:%M") if d.shift_end else None,
            "consultation_fee": str(d.consultation_fee), "is_active": d.is_active,
        })

        return Response({
            "center": {"name": DHAKA["name"] if (lat, lng) == (DHAKA["lat"], DHAKA["lng"]) else "", "lat": lat, "lng": lng},
            "radius_km": radius,
            "hospitals": hospital_rows,
            "doctors": doctor_rows,
            "unplaced": {
                "hospitals": Hospital.objects.filter(Q(latitude__isnull=True) | Q(longitude__isnull=True)).count(),
                "doctors": Doctor.objects.filter(Q(latitude__isnull=True) | Q(longitude__isnull=True)).count(),
            },
        })
