import math
from datetime import timedelta

import django_filters
from django.db.models import Count, Max, Prefetch, ProtectedError, Q, Sum
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import serializers as drf_serializers
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from hospitals.models import Hospital

from audit.mixins import AuditedViewSetMixin

from .models import Ambulance, AmbulanceTrip, LocationPing, new_tracking_token
from .pricing import (
    AVG_SPEED_KMH, DEFAULT_RATES, NIGHT_SURCHARGE, ROAD_FACTOR, SIGNAL_TIMEOUT_SECONDS, eta_minutes, is_night,
    quote_fare, road_km, travel_minutes,
)
from .serializers import AmbulanceSerializer, TripCreateSerializer, TripSerializer
from .services import DispatchError, advance_trip, cancel_trip, create_trip, is_online, record_location


def _active_trips_prefetch():
    return Prefetch("trips", queryset=AmbulanceTrip.objects.filter(status__in=AmbulanceTrip.ACTIVE), to_attr="active_trips")


def _float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


PERIOD_DAYS = {"today": 1, "7d": 7, "30d": 30}


def period_start(period):
    """Start of 'today' / last 7 / last 30 days (whole local days, today included); None = all time."""
    days = PERIOD_DAYS.get(period)
    if not days:
        return None
    midnight = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight - timedelta(days=days - 1)


class AmbulanceViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    rbac_perms = {"read": "ambulances.view", "*": "ambulances.manage"}
    audit_module = "ambulances"
    serializer_class = AmbulanceSerializer
    filterset_fields = ["status", "type", "base_hospital"]
    search_fields = ["vehicle_no", "driver_name", "driver_phone"]
    ordering_fields = ["vehicle_no", "driver_name", "last_seen_at", "status"]

    def get_queryset(self):
        return Ambulance.objects.select_related("base_hospital").prefetch_related(_active_trips_prefetch())

    def destroy(self, request, *args, **kwargs):
        ambulance = self.get_object()
        try:
            ambulance.delete()
        except ProtectedError:
            return Response({"detail": f"{ambulance.vehicle_no} has trip history, so it can't be deleted. "
                                       "Set its status to Off duty instead."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"])
    def regenerate_token(self, request, pk=None):
        """Issue a new device token; the old one stops working immediately."""
        ambulance = self.get_object()
        ambulance.tracking_token = new_tracking_token()
        ambulance.save(update_fields=["tracking_token", "updated_at"])
        return Response(self.get_serializer(ambulance).data)

    @action(detail=True, methods=["post"])
    def location(self, request, pk=None):
        """Set the position by hand (e.g. the driver phoned in their location)."""
        lat, lng = _float(request.data.get("latitude")), _float(request.data.get("longitude"))
        if lat is None or lng is None or not (-90 <= lat <= 90 and -180 <= lng <= 180):
            return Response({"detail": "Send a valid latitude and longitude."}, status=status.HTTP_400_BAD_REQUEST)
        ambulance = self.get_object()
        record_location(ambulance, lat, lng, speed_kmh=0)
        return Response(self.get_serializer(ambulance).data)


@extend_schema(tags=["ambulances"], summary="Live tracking snapshot", responses=OpenApiTypes.OBJECT)
class LiveView(APIView):
    """Everything the live tracking screen needs in one small response (polled every few seconds)."""
    rbac_perms = {"read": "ambulances.view"}

    def get(self, request):
        now = timezone.now()
        start_of_day = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
        ambulances = list(Ambulance.objects.select_related("base_hospital").prefetch_related(_active_trips_prefetch()))
        active = list(
            AmbulanceTrip.objects.filter(status__in=AmbulanceTrip.ACTIVE)
            .select_related("ambulance", "destination_hospital", "patient")
            .order_by("created_at")
        )

        # Route driven so far on each active trip (pings since dispatch, capped).
        trails = {}
        for trip in active:
            pings = (LocationPing.objects.filter(ambulance_id=trip.ambulance_id, recorded_at__gte=trip.created_at)
                     .order_by("-recorded_at").values_list("latitude", "longitude")[:120])
            trails[trip.ambulance_id] = [[float(a), float(b)] for a, b in reversed(pings)]

        trip_rows = []
        for trip in active:
            amb = trip.ambulance
            target = (trip.pickup_lat, trip.pickup_lng) if trip.status == AmbulanceTrip.Status.DISPATCHED else (trip.destination_lat, trip.destination_lng)
            remaining = road_km(amb.latitude, amb.longitude, *target) if amb.latitude is not None else None
            trip_rows.append({
                **TripSerializer(trip).data,
                "remaining_km": remaining,
                "eta_minutes": travel_minutes(remaining) if remaining is not None else None,
            })

        today = AmbulanceTrip.objects.filter(created_at__gte=start_of_day)
        totals = today.aggregate(
            trips=Count("id"),
            completed=Count("id", filter=Q(status=AmbulanceTrip.Status.COMPLETED)),
            revenue=Sum("final_fare", filter=Q(status=AmbulanceTrip.Status.COMPLETED)),
        )
        online = {a.pk: is_online(a, now) for a in ambulances}
        S = Ambulance.Status
        return Response({
            "server_time": now.isoformat(),
            "signal_timeout_seconds": SIGNAL_TIMEOUT_SECONDS,
            "night_pricing": is_night(now),
            "stats": {
                "total": len(ambulances),
                "available": sum(1 for a in ambulances if a.status == S.AVAILABLE and online[a.pk]),
                "on_trip": sum(1 for a in ambulances if a.status == S.ON_TRIP),
                "off_duty": sum(1 for a in ambulances if a.status in (S.OFFLINE, S.MAINTENANCE)),
                "no_signal": sum(1 for a in ambulances if a.status in (S.AVAILABLE, S.ON_TRIP) and not online[a.pk]),
                "trips_today": totals["trips"],
                "completed_today": totals["completed"],
                "revenue_today": float(totals["revenue"] or 0),
            },
            "ambulances": [
                {
                    "id": a.pk, "vehicle_no": a.vehicle_no, "type": a.type, "driver_name": a.driver_name,
                    "driver_phone": a.driver_phone, "status": a.status, "base_hospital_name": a.base_hospital.name if a.base_hospital else "",
                    "latitude": float(a.latitude) if a.latitude is not None else None,
                    "longitude": float(a.longitude) if a.longitude is not None else None,
                    "speed_kmh": float(a.speed_kmh) if a.speed_kmh is not None else None,
                    "is_online": online[a.pk],
                    "last_seen_seconds": int((now - a.last_seen_at).total_seconds()) if a.last_seen_at else None,
                    "active_trip_id": a.active_trips[0].pk if a.active_trips else None,
                    "base_fare": float(a.base_fare), "per_km_rate": float(a.per_km_rate), "min_fare": float(a.min_fare),
                    "trail": trails.get(a.pk, []),
                }
                for a in ambulances
            ],
            "trips": trip_rows,
        })


@extend_schema(tags=["ambulances"], summary="Dispatch quote", responses=OpenApiTypes.OBJECT, parameters=[
    OpenApiParameter("pickup_lat", OpenApiTypes.NUMBER, required=True), OpenApiParameter("pickup_lng", OpenApiTypes.NUMBER, required=True),
    OpenApiParameter("hospital", OpenApiTypes.INT), OpenApiParameter("destination_lat", OpenApiTypes.NUMBER), OpenApiParameter("destination_lng", OpenApiTypes.NUMBER)])
class QuoteView(APIView):
    """
    Pickup only  → nearest hospitals to take the patient to.
    With a destination → every available, online ambulance with its ETA to the pickup and its fare.
    """
    rbac_perms = {"read": "ambulances.view"}

    def get(self, request):
        p = request.query_params
        plat, plng = _float(p.get("pickup_lat")), _float(p.get("pickup_lng"))
        if plat is None or plng is None:
            return Response({"detail": "pickup_lat and pickup_lng are required."}, status=status.HTTP_400_BAD_REQUEST)

        hospitals = Hospital.objects.filter(latitude__isnull=False, longitude__isnull=False, is_active=True)
        nearest = sorted(
            ({"id": h.pk, "name": h.name, "address": h.address, "emergency_available": h.emergency_available,
              "latitude": float(h.latitude), "longitude": float(h.longitude),
              "distance_km": road_km(plat, plng, h.latitude, h.longitude)} for h in hospitals),
            key=lambda h: h["distance_km"],
        )[:8]

        dlat, dlng = _float(p.get("destination_lat")), _float(p.get("destination_lng"))
        if p.get("hospital"):
            if not p["hospital"].isdigit():
                return Response({"detail": "Send the hospital id as a number."}, status=status.HTTP_400_BAD_REQUEST)
            hospital = next((h for h in nearest if str(h["id"]) == p["hospital"]), None) or \
                Hospital.objects.filter(pk=p["hospital"], latitude__isnull=False).values("latitude", "longitude").first()
            if hospital:
                dlat, dlng = float(hospital["latitude"]), float(hospital["longitude"])
        response = {
            "pickup": {"lat": plat, "lng": plng},
            "nearest_hospitals": nearest,
            "night_pricing": is_night(),
            "pricing_rules": {"road_factor": ROAD_FACTOR, "avg_speed_kmh": AVG_SPEED_KMH,
                              "night_surcharge_percent": int(NIGHT_SURCHARGE * 100), "default_rates": DEFAULT_RATES},
        }
        if dlat is None or dlng is None:
            return Response(response)

        trip_km = road_km(plat, plng, dlat, dlng)
        options, unavailable = [], 0
        now = timezone.now()
        for amb in Ambulance.objects.filter(status=Ambulance.Status.AVAILABLE):
            if not is_online(amb, now) or amb.latitude is None:
                unavailable += 1
                continue
            to_pickup = road_km(amb.latitude, amb.longitude, plat, plng)
            options.append({
                "ambulance": {"id": amb.pk, "vehicle_no": amb.vehicle_no, "type": amb.type,
                              "driver_name": amb.driver_name, "driver_phone": amb.driver_phone},
                "to_pickup_km": to_pickup,
                "eta_minutes": eta_minutes(to_pickup),
                "fare": quote_fare(amb, trip_km),
            })
        options.sort(key=lambda o: (o["eta_minutes"], o["fare"]["total"]))
        response.update({
            "destination": {"lat": dlat, "lng": dlng},
            "trip_km": trip_km,
            "trip_minutes": travel_minutes(trip_km),
            "options": options,
            "available_without_signal": unavailable,
        })
        return Response(response)


@extend_schema(tags=["ambulances"], summary="Drivers, fares and period totals", responses=OpenApiTypes.OBJECT, parameters=[
    OpenApiParameter("period", OpenApiTypes.STR, enum=["today", "7d", "30d", "all"]), OpenApiParameter("quote_km", OpenApiTypes.NUMBER),
    OpenApiParameter("search", OpenApiTypes.STR), OpenApiParameter("type", OpenApiTypes.STR), OpenApiParameter("status", OpenApiTypes.STR)])
class DriversView(APIView):
    """
    Driver / fleet table: each ambulance with its rate card, a price for `quote_km`, and its trips,
    kilometres and revenue in the chosen period.
    GET /api/ambulances/drivers/?period=today|7d|30d|all&quote_km=10&search=&type=&status=
    """
    rbac_perms = {"read": "ambulances.view"}

    def get(self, request):
        p = request.query_params
        period = p.get("period", "30d")
        since = period_start(period)
        quote_km = _float(p.get("quote_km"))
        quote_km = quote_km if quote_km is not None and 0 < quote_km <= 1000 else 10

        in_period = Q(trips__created_at__gte=since) if since else Q()
        done = in_period & Q(trips__status=AmbulanceTrip.Status.COMPLETED)
        qs = (
            Ambulance.objects.select_related("base_hospital").prefetch_related(_active_trips_prefetch())
            .annotate(
                trips_completed=Count("trips", filter=done),
                trips_cancelled=Count("trips", filter=in_period & Q(trips__status=AmbulanceTrip.Status.CANCELLED)),
                total_km=Sum("trips__distance_km", filter=done),
                revenue=Sum("trips__final_fare", filter=done),
                last_trip_at=Max("trips__created_at"),
            )
            .order_by("driver_name")
        )
        if p.get("search"):
            s = p["search"].strip()
            qs = qs.filter(Q(driver_name__icontains=s) | Q(vehicle_no__icontains=s) | Q(driver_phone__icontains=s))
        if p.get("type"):
            qs = qs.filter(type=p["type"])
        if p.get("status"):
            qs = qs.filter(status=p["status"])

        now = timezone.now()
        rows = []
        for a in qs:
            km = float(a.total_km or 0)
            revenue = float(a.revenue or 0)
            trip = a.active_trips[0] if a.active_trips else None
            rows.append({
                "id": a.pk, "vehicle_no": a.vehicle_no, "type": a.type, "driver_name": a.driver_name,
                "driver_phone": a.driver_phone, "driver_license": a.driver_license, "status": a.status,
                "is_online": is_online(a, now),
                "last_seen_seconds": int((now - a.last_seen_at).total_seconds()) if a.last_seen_at else None,
                "base_hospital_name": a.base_hospital.name if a.base_hospital else "",
                "base_fare": float(a.base_fare), "per_km_rate": float(a.per_km_rate), "min_fare": float(a.min_fare),
                "quote": quote_fare(a, quote_km),
                "trips_completed": a.trips_completed, "trips_cancelled": a.trips_cancelled,
                "total_km": round(km, 2), "revenue": revenue,
                "avg_fare": round(revenue / a.trips_completed) if a.trips_completed else None,
                "avg_per_km": round(revenue / km, 1) if km else None,
                "last_trip_at": a.last_trip_at.isoformat() if a.last_trip_at else None,
                "active_trip": {"id": trip.pk, "status": trip.status} if trip else None,
            })

        total_trips = sum(r["trips_completed"] for r in rows)
        total_km = sum(r["total_km"] for r in rows)
        total_revenue = sum(r["revenue"] for r in rows)
        return Response({
            "period": period if since else "all",
            "since": since.isoformat() if since else None,
            "quote_km": quote_km,
            "night_pricing": is_night(now),
            "summary": {
                "drivers": len(rows),
                "on_duty": sum(1 for r in rows if r["status"] in (Ambulance.Status.AVAILABLE, Ambulance.Status.ON_TRIP)),
                "trips": total_trips,
                "cancelled": sum(r["trips_cancelled"] for r in rows),
                "km": round(total_km, 2),
                "revenue": total_revenue,
                "avg_fare": round(total_revenue / total_trips) if total_trips else None,
                "avg_per_km": round(total_revenue / total_km, 1) if total_km else None,
            },
            "drivers": rows,
        })


class TripFilter(django_filters.FilterSet):
    period = django_filters.CharFilter(method="filter_period")
    # Datetime bounds rather than created_at__date (which needs MySQL time zone tables outside UTC).
    date_from = django_filters.DateFilter(method="filter_date_from")
    date_to = django_filters.DateFilter(method="filter_date_to")

    class Meta:
        model = AmbulanceTrip
        fields = ["status", "ambulance", "patient"]

    def filter_period(self, queryset, name, value):
        since = period_start(value)
        return queryset.filter(created_at__gte=since) if since else queryset

    @staticmethod
    def _day_start(day):
        return timezone.make_aware(timezone.datetime.combine(day, timezone.datetime.min.time()))

    def filter_date_from(self, queryset, name, value):
        return queryset.filter(created_at__gte=self._day_start(value))

    def filter_date_to(self, queryset, name, value):
        return queryset.filter(created_at__lt=self._day_start(value + timedelta(days=1)))


class TripViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    rbac_perms = {"read": "ambulances.view", "*": "ambulances.dispatch"}
    filterset_class = TripFilter
    search_fields = ["patient_name", "contact_phone", "ambulance__vehicle_no", "ambulance__driver_name", "destination_address", "pickup_address"]
    ordering_fields = ["created_at", "completed_at", "estimated_fare", "final_fare", "distance_km"]

    def get_queryset(self):
        qs = AmbulanceTrip.objects.select_related("ambulance", "destination_hospital", "patient")
        if self.request.query_params.get("active") == "true":
            qs = qs.filter(status__in=AmbulanceTrip.ACTIVE)
        return qs

    def get_serializer_class(self):
        return TripCreateSerializer if self.action == "create" else TripSerializer

    def create(self, request, *args, **kwargs):
        serializer = TripCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            trip = create_trip(**serializer.validated_data, dispatched_by=request.user)
        except DispatchError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(TripSerializer(trip).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def advance(self, request, pk=None):
        final_fare = request.data.get("final_fare")
        fare = _float(final_fare)
        if final_fare not in (None, "") and (fare is None or not math.isfinite(fare) or fare < 0):
            return Response({"detail": "Final fare must be a positive number."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            trip = advance_trip(self.get_object(), final_fare=final_fare if final_fare not in (None, "") else None)
        except DispatchError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(TripSerializer(trip).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        try:
            trip = cancel_trip(self.get_object())
        except DispatchError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(TripSerializer(trip).data)


@extend_schema(tags=["tracking"], summary="Driver device location ping",
               request=inline_serializer("TrackingPing", {"latitude": drf_serializers.FloatField(), "longitude": drf_serializers.FloatField(),
                                                          "speed_kmh": drf_serializers.FloatField(required=False)}),
               responses=OpenApiTypes.OBJECT,
               parameters=[OpenApiParameter("X-Tracking-Token", OpenApiTypes.STR, OpenApiParameter.HEADER, required=True,
                                            description="The ambulance's tracking token (admin → edit ambulance).")])
class TrackingPingView(APIView):
    """
    Called by the driver's phone / GPS device, not by admins:
        POST /api/tracking/ping/   header  X-Tracking-Token: <ambulance token>
        {"latitude": 23.81, "longitude": 90.41, "speed_kmh": 32}
    """

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "tracking"

    def post(self, request):
        token = request.headers.get("X-Tracking-Token", "")
        ambulance = Ambulance.objects.filter(tracking_token=token).first() if token else None
        if ambulance is None:
            return Response({"detail": "Unknown tracking token."}, status=status.HTTP_401_UNAUTHORIZED)
        lat, lng = _float(request.data.get("latitude")), _float(request.data.get("longitude"))
        if lat is None or lng is None or not (-90 <= lat <= 90 and -180 <= lng <= 180):
            return Response({"detail": "Send a valid latitude and longitude."}, status=status.HTTP_400_BAD_REQUEST)
        speed = _float(request.data.get("speed_kmh"))
        if speed is not None and not 0 <= speed <= 250:
            speed = None
        record_location(ambulance, lat, lng, speed_kmh=speed)
        trip = ambulance.trips.filter(status__in=AmbulanceTrip.ACTIVE).first()
        return Response({"ok": True, "status": ambulance.status, "active_trip": TripSerializer(trip).data if trip else None})
