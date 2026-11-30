"""Mobile app API (/api/app/). Public browsing endpoints need no login; everything personal needs a Bearer token."""
from datetime import datetime, timedelta

from django.contrib.auth import authenticate
from django.db.models import Count, Q
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import generics, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenRefreshView

from ambulances.models import Ambulance, AmbulanceTrip
from audit.models import LoginHistory
from audit.services import record_login
from ambulances.pricing import eta_minutes, is_night, quote_fare, road_km, straight_km, travel_minutes
from ambulances.services import DispatchError, cancel_trip, create_trip, is_online
from hms.models import Appointment, Department, Doctor, Patient
from hms.serializers import AppointmentSerializer, slots_for
from hms.services import notify_appointment
from hospitals.models import Hospital, HospitalRequest
from hospitals.serializers import HospitalSerializer, validate_coordinates

from . import password_reset
from .serializers import (
    AmbulanceQuoteSerializer, AmbulanceRequestSerializer, AppAmbulanceTripSerializer, AppAppointmentSerializer,
    AppDepartmentSerializer, AppDoctorSerializer, AppHospitalRequestSerializer, AppHospitalSerializer,
    AppChangePasswordSerializer, AppointmentBookSerializer, AppUserSerializer, AuthResponseSerializer,
    DeleteAccountSerializer, DetailSerializer, ForgotPasswordSerializer, HospitalClaimSerializer,
    HospitalSubmitSerializer, LoginSerializer, LogoutSerializer, PatientProfileSerializer, RegisterSerializer,
    ResetPasswordSerializer, ResetTokenSerializer, SlotsResponseSerializer, VerifyResetCodeSerializer,
)

SLOT_MINUTES = 20
MAX_UPCOMING_APPOINTMENTS = 5

T_AUTH, T_PROFILE = "App · Auth", "App · Profile"
T_DIRECTORY, T_APPOINTMENTS = "App · Doctors & hospitals", "App · Appointments"
T_HOSPITAL_REQ, T_AMBULANCE = "App · Hospital requests", "App · Ambulance"

LAT_LNG_PARAMS = [
    OpenApiParameter("lat", OpenApiTypes.NUMBER, description="Your latitude. With `lng`, results are sorted nearest first and include `distance_km`."),
    OpenApiParameter("lng", OpenApiTypes.NUMBER, description="Your longitude."),
    OpenApiParameter("radius_km", OpenApiTypes.NUMBER, description="Only results within this many km (default 25, max 300). Needs lat/lng."),
]


def tokens_for(user):
    refresh = RefreshToken.for_user(user)
    return {"access": str(refresh.access_token), "refresh": str(refresh)}


def auth_response(user, request, code=status.HTTP_200_OK):
    return Response({**tokens_for(user), "user": AppUserSerializer(user, context={"request": request}).data}, status=code)


def patient_for(user):
    """The patient record linked to this account, created from the profile on first use."""
    patient = Patient.objects.filter(user=user).first()
    if patient:
        return patient
    first, _, last = (user.full_name or user.email.split("@")[0]).partition(" ")
    return Patient.objects.create(user=user, first_name=first, last_name=last, gender=user.gender,
                                  phone=user.phone, email=user.email)


def _float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def nearby(request, items):
    """Sort/filter objects that have latitude/longitude by distance from ?lat=&lng= (sets .distance_km)."""
    lat, lng = _float(request.query_params.get("lat")), _float(request.query_params.get("lng"))
    if lat is None or lng is None:
        return None
    radius = min(max(_float(request.query_params.get("radius_km")) or 25, 1), 300)
    rows = []
    for item in items:
        if item.latitude is None:
            continue
        item.distance_km = round(straight_km(lat, lng, item.latitude, item.longitude), 2)
        if item.distance_km <= radius:
            rows.append(item)
    return sorted(rows, key=lambda i: i.distance_km)


class ListNearbyMixin:
    """list() that switches to distance order when lat/lng are given."""

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        rows = nearby(request, queryset)
        if rows is None:
            return super().list(request, *args, **kwargs)
        page = self.paginate_queryset(rows)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


# =========================================================================== Auth
class AuthView(generics.GenericAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "auth"


@extend_schema(tags=[T_AUTH], summary="Register", responses={201: AuthResponseSerializer},
               examples=[OpenApiExample("Register", request_only=True, value={
                   "full_name": "Rahim Uddin", "email": "rahim@example.com", "phone": "+8801711000000",
                   "gender": "male", "password": "Str0ng-pass!"})])
class RegisterView(AuthView):
    """Create an app account and sign in. Returns tokens like login."""

    serializer_class = RegisterSerializer

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return auth_response(serializer.save(), request, status.HTTP_201_CREATED)


@extend_schema(tags=[T_AUTH], summary="Login", responses={200: AuthResponseSerializer, 400: DetailSerializer},
               examples=[OpenApiExample("Login", request_only=True, value={"email": "rahim@example.com", "password": "Str0ng-pass!"})])
class LoginView(AuthView):
    """Sign in with email and password."""

    serializer_class = LoginSerializer

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"].strip().lower()
        user = authenticate(request, email=email, password=serializer.validated_data["password"])
        if user is None:
            record_login(request, email, success=False, reason="Wrong email or password", channel=LoginHistory.Channel.APP)
            return Response({"detail": "Wrong email or password."}, status=status.HTTP_400_BAD_REQUEST)
        record_login(request, email, user=user, success=True, channel=LoginHistory.Channel.APP)
        return auth_response(user, request)


@extend_schema(tags=[T_AUTH], summary="Refresh tokens")
class RefreshView(TokenRefreshView):
    """Swap a refresh token for a new access token (and a new refresh token; the old one stops working)."""

    throttle_scope = "auth"


@extend_schema(tags=[T_AUTH], summary="Logout", request=LogoutSerializer, responses={200: DetailSerializer})
class LogoutView(generics.GenericAPIView):
    """Revoke the refresh token on this device."""

    permission_classes = [IsAuthenticated]
    serializer_class = LogoutSerializer

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            RefreshToken(serializer.validated_data["refresh"]).blacklist()
        except TokenError:
            pass  # already invalid: the outcome is the same
        return Response({"detail": "Logged out."})


@extend_schema(tags=[T_AUTH], summary="Forgot password: send code", responses={200: DetailSerializer},
               examples=[OpenApiExample("Forgot password", request_only=True, value={"email": "rahim@example.com"})])
class ForgotPasswordView(AuthView):
    """Email a 6-digit reset code (valid 15 minutes). Always answers the same, so it can't reveal which emails exist."""

    serializer_class = ForgotPasswordSerializer
    throttle_scope = "password_reset"

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        password_reset.send_reset_code(serializer.validated_data["email"])
        return Response({"detail": "If an account exists for this email, a 6-digit code has been sent."})


@extend_schema(tags=[T_AUTH], summary="Forgot password: verify code", responses={200: ResetTokenSerializer, 400: DetailSerializer},
               examples=[OpenApiExample("Verify code", request_only=True, value={"email": "rahim@example.com", "code": "123456"})])
class VerifyResetCodeView(AuthView):
    """Check the emailed code. Returns a `reset_token` for the final step. 5 wrong tries cancel the code."""

    serializer_class = VerifyResetCodeSerializer

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            token = password_reset.verify_code(serializer.validated_data["email"], serializer.validated_data["code"])
        except password_reset.ResetError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"reset_token": token})


@extend_schema(tags=[T_AUTH], summary="Forgot password: set new password", responses={200: DetailSerializer, 400: DetailSerializer},
               examples=[OpenApiExample("Reset password", request_only=True, value={"reset_token": "<from verify-reset-code>", "new_password": "N3w-Str0ng-pass!"})])
class ResetPasswordView(AuthView):
    """Set a new password with the `reset_token`. Signs the account out on every device."""

    serializer_class = ResetPasswordSerializer

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            password_reset.reset_password(serializer.validated_data["reset_token"], serializer.validated_data["new_password"])
        except password_reset.ResetError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"detail": "Password changed. Log in with your new password."})


@extend_schema(tags=[T_AUTH], summary="Change password", responses={200: DetailSerializer})
class ChangePasswordView(generics.GenericAPIView):
    """Change the password while logged in."""

    permission_classes = [IsAuthenticated]
    serializer_class = AppChangePasswordSerializer

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        request.user.set_password(serializer.validated_data["new_password"])
        request.user.save(update_fields=["password"])
        return Response({"detail": "Password changed."})


# =========================================================================== Profile
@extend_schema_view(
    get=extend_schema(tags=[T_PROFILE], summary="My account"),
    patch=extend_schema(tags=[T_PROFILE], summary="Update my account",
                        description="JSON, or multipart/form-data to upload `avatar`."),
    delete=extend_schema(tags=[T_PROFILE], summary="Delete my account", request=DeleteAccountSerializer,
                         responses={204: None, 400: DetailSerializer},
                         description="Permanently deletes the account. Medical and trip records are kept without the link."),
)
class MeView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "patch", "delete", "head", "options"]
    serializer_class = AppUserSerializer

    def get_object(self):
        return self.request.user

    def destroy(self, request, *args, **kwargs):
        serializer = DeleteAccountSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if not request.user.check_password(serializer.validated_data["password"]):
            return Response({"detail": "Password is incorrect."}, status=status.HTTP_400_BAD_REQUEST)
        if request.user.is_staff:
            return Response({"detail": "Staff accounts can't be deleted from the app."}, status=status.HTTP_400_BAD_REQUEST)
        password_reset.logout_everywhere(request.user)
        request.user.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema_view(
    get=extend_schema(tags=[T_PROFILE], summary="My medical profile", description="Created from the account on first use."),
    put=extend_schema(tags=[T_PROFILE], summary="Replace my medical profile"),
    patch=extend_schema(tags=[T_PROFILE], summary="Update my medical profile"),
)
class PatientProfileView(generics.RetrieveUpdateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = PatientProfileSerializer

    def get_object(self):
        return patient_for(self.request.user)


# =========================================================================== Directory
@extend_schema(tags=[T_DIRECTORY], summary="Departments")
class DepartmentListView(generics.ListAPIView):
    """All open departments with how many doctors work in each."""

    permission_classes = [AllowAny]
    serializer_class = AppDepartmentSerializer
    pagination_class = None

    def get_queryset(self):
        active = Q(doctors__is_active=True)
        return Department.objects.filter(is_active=True).annotate(doctor_count=Count("doctors", filter=active)).order_by("name")


@extend_schema_view(
    list=extend_schema(tags=[T_DIRECTORY], summary="Doctors", parameters=LAT_LNG_PARAMS),
    retrieve=extend_schema(tags=[T_DIRECTORY], summary="Doctor details"),
)
class DoctorViewSet(ListNearbyMixin, viewsets.ReadOnlyModelViewSet):
    """Doctors taking appointments. Search by name, specialist, designation or chamber."""

    permission_classes = [AllowAny]
    serializer_class = AppDoctorSerializer
    filterset_fields = ["department", "gender"]
    search_fields = ["first_name", "last_name", "specialization", "designation", "chamber", "department__name"]
    ordering_fields = ["first_name", "experience_years", "consultation_fee"]

    def get_queryset(self):
        return Doctor.objects.filter(is_active=True).select_related("department").order_by("first_name", "last_name")

    @extend_schema(tags=[T_DIRECTORY], summary="Doctor's free time slots", responses={200: SlotsResponseSerializer},
                   parameters=[OpenApiParameter("date", OpenApiTypes.DATE, required=True, description="YYYY-MM-DD")])
    @action(detail=True, methods=["get"])
    def slots(self, request, pk=None):
        """20-minute slots in the doctor's shift for one day; booked or past slots are `available: false`."""
        doctor = self.get_object()
        try:
            day = datetime.strptime(request.query_params.get("date", ""), "%Y-%m-%d").date()
        except ValueError:
            raise ValidationError({"date": "Send date as YYYY-MM-DD."})
        # Same rules as staff booking: weekly schedule per day, leave, booked and past slots.
        info = slots_for(doctor, day) if day >= timezone.localdate() else {"works": False, "slot_minutes": None, "slots": []}
        slots = [{"time": datetime.strptime(x["time"], "%H:%M").time(), "available": x["available"]} for x in info["slots"]]
        return Response(SlotsResponseSerializer({"date": day, "works_this_day": info["works"],
                                                 "slot_minutes": info["slot_minutes"] or SLOT_MINUTES, "slots": slots}).data)


@extend_schema_view(
    list=extend_schema(tags=[T_DIRECTORY], summary="Hospitals", parameters=LAT_LNG_PARAMS + [
        OpenApiParameter("hospital_type", OpenApiTypes.STR), OpenApiParameter("emergency_available", OpenApiTypes.BOOL)]),
    retrieve=extend_schema(tags=[T_DIRECTORY], summary="Hospital details"),
)
class HospitalViewSet(ListNearbyMixin, viewsets.ReadOnlyModelViewSet):
    """Hospitals in the directory ("Search hospital" screen). Search by name or place."""

    serializer_class = AppHospitalSerializer
    filterset_fields = ["hospital_type", "emergency_available", "city"]
    search_fields = ["name", "street", "city", "state", "country"]
    ordering_fields = ["name"]

    def get_permissions(self):
        return [IsAuthenticated()] if self.action in ("claim", "submit") else [AllowAny()]

    def get_queryset(self):
        return Hospital.objects.filter(is_active=True).order_by("name")

    @extend_schema(tags=[T_HOSPITAL_REQ], summary="Claim this hospital", request=HospitalClaimSerializer,
                   responses={201: AppHospitalRequestSerializer, 400: DetailSerializer},
                   examples=[OpenApiExample("Claim", request_only=True, value={"first_name": "Rahim", "last_name": "Uddin"})])
    @action(detail=True, methods=["post"])
    def claim(self, request, pk=None):
        """"Claim The Hospital": ask to become its manager. An admin approves or rejects it."""
        hospital = self.get_object()
        serializer = HospitalClaimSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if hospital.manager_id:
            return Response({"detail": "This hospital already has a manager."}, status=status.HTTP_400_BAD_REQUEST)
        if HospitalRequest.objects.filter(hospital=hospital, user=request.user, status=HospitalRequest.Status.PENDING).exists():
            return Response({"detail": "You already have a pending request for this hospital."}, status=status.HTTP_400_BAD_REQUEST)
        req = HospitalRequest.objects.create(hospital=hospital, user=request.user, type=HospitalRequest.Type.MANAGER,
                                             **serializer.validated_data)
        return Response(AppHospitalRequestSerializer(req).data, status=status.HTTP_201_CREATED)

    @extend_schema(tags=[T_HOSPITAL_REQ], summary="Add a hospital that isn't listed", request=HospitalSubmitSerializer,
                   responses={201: AppHospitalRequestSerializer},
                   examples=[OpenApiExample("Add hospital", request_only=True, value={
                       "first_name": "Rahim", "last_name": "Uddin", "name": "Green Life Clinic", "phone": "+88029611111",
                       "email": "info@greenlife.example.org", "street": "Road 7, Dhanmondi", "city": "Dhaka",
                       "state": "Dhaka Division", "country": "Bangladesh", "website": "https://greenlife.example.org",
                       "facebook": "https://facebook.com/greenlife", "latitude": "23.746100", "longitude": "90.374200"})])
    @action(detail=False, methods=["post"])
    def submit(self, request):
        """"Can't find your hospital? Add it manually." It stays hidden until an admin approves you as manager."""
        serializer = HospitalSubmitSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        claimant = {"first_name": data.pop("first_name"), "last_name": data.pop("last_name", "")}
        hospital_serializer = HospitalSerializer(data={**data, "is_active": False})  # reuses the admin validation
        hospital_serializer.is_valid(raise_exception=True)
        hospital = hospital_serializer.save(created_by=request.user)
        req = HospitalRequest.objects.create(hospital=hospital, user=request.user, type=HospitalRequest.Type.NEW_HOSPITAL, **claimant)
        return Response(AppHospitalRequestSerializer(req).data, status=status.HTTP_201_CREATED)


@extend_schema(tags=[T_HOSPITAL_REQ], summary="My hospital requests")
class MyHospitalRequestsView(generics.ListAPIView):
    """Claims and new-hospital submissions you sent, with their review status."""

    permission_classes = [IsAuthenticated]
    serializer_class = AppHospitalRequestSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):  # docs generation has no user
            return HospitalRequest.objects.none()
        return HospitalRequest.objects.filter(user=self.request.user).select_related("hospital").order_by("-created_at")


# =========================================================================== Appointments
@extend_schema_view(
    list=extend_schema(tags=[T_APPOINTMENTS], summary="My appointments", parameters=[
        OpenApiParameter("when", OpenApiTypes.STR, enum=["upcoming", "past"], description="upcoming = today and later, soonest first.")]),
    retrieve=extend_schema(tags=[T_APPOINTMENTS], summary="Appointment details"),
    create=extend_schema(tags=[T_APPOINTMENTS], summary="Book an appointment", request=AppointmentBookSerializer,
                         responses={201: AppAppointmentSerializer},
                         examples=[OpenApiExample("Book", request_only=True, value={
                             "doctor": 1, "date": "2026-12-02", "time": "10:20", "type": "consultation", "reason": "Fever for 3 days"})]),
)
class AppointmentViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    permission_classes = [IsAuthenticated]
    serializer_class = AppAppointmentSerializer
    filterset_fields = ["status"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Appointment.objects.none()
        qs = Appointment.objects.filter(patient__user=self.request.user).select_related("doctor", "doctor__department")
        when = self.request.query_params.get("when")
        today = timezone.localdate()
        if when == "upcoming":
            return qs.filter(date__gte=today).order_by("date", "time")
        if when == "past":
            return qs.filter(date__lt=today).order_by("-date", "-time")
        return qs.order_by("-date", "-time")

    def create(self, request, *args, **kwargs):
        book = AppointmentBookSerializer(data=request.data)
        book.is_valid(raise_exception=True)
        d = book.validated_data
        now = timezone.localtime()
        if d["date"] < now.date() or (d["date"] == now.date() and d["time"] <= now.time()):
            raise ValidationError({"time": "Choose a time in the future."})
        patient = patient_for(request.user)
        upcoming = Appointment.objects.filter(patient=patient, status=Appointment.Status.SCHEDULED, date__gte=now.date()).count()
        if upcoming >= MAX_UPCOMING_APPOINTMENTS:
            raise ValidationError({"detail": f"You can have up to {MAX_UPCOMING_APPOINTMENTS} upcoming appointments."})
        # Same rules as staff booking: working days, shift hours, no double booking; fee = doctor's fee.
        serializer = AppointmentSerializer(data={"patient": patient.pk, "doctor": d["doctor"].pk, "date": d["date"],
                                                 "time": d["time"], "type": d["type"], "reason": d.get("reason", "")})
        serializer.is_valid(raise_exception=True)
        appointment = serializer.save(created_by=request.user)
        notify_appointment(appointment, "booked", actor=request.user)
        return Response(AppAppointmentSerializer(appointment).data, status=status.HTTP_201_CREATED)

    @extend_schema(tags=[T_APPOINTMENTS], summary="Cancel an appointment", request=None,
                   responses={200: AppAppointmentSerializer, 400: DetailSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        appointment = self.get_object()
        if appointment.status != Appointment.Status.SCHEDULED or appointment.date < timezone.localdate():
            return Response({"detail": "Only upcoming scheduled appointments can be cancelled."}, status=status.HTTP_400_BAD_REQUEST)
        appointment.status = Appointment.Status.CANCELLED
        appointment.cancel_reason = "Cancelled by the patient in the app"
        appointment.cancelled_at = timezone.now()
        appointment.cancelled_by = request.user
        appointment.save(update_fields=["status", "cancel_reason", "cancelled_at", "cancelled_by", "updated_at"])
        notify_appointment(appointment, "cancelled", actor=request.user, note="Cancelled by the patient.")
        return Response(AppAppointmentSerializer(appointment).data)


# =========================================================================== Ambulance
def _destination(data):
    hospital = data.get("destination_hospital")
    if hospital is not None:
        return hospital, hospital.latitude, hospital.longitude
    lat, lng = data.get("destination_lat"), data.get("destination_lng")
    if lat is None or lng is None:
        raise ValidationError({"destination_hospital": "Choose a hospital, or send destination_lat and destination_lng."})
    validate_coordinates({"latitude": lat, "longitude": lng})
    return None, lat, lng


def _free_ambulances(pickup_lat, pickup_lng, kind=None):
    now = timezone.now()
    qs = Ambulance.objects.filter(status=Ambulance.Status.AVAILABLE, latitude__isnull=False)
    if kind:
        qs = qs.filter(type=kind)
    free = [a for a in qs if is_online(a, now)]
    return sorted(free, key=lambda a: road_km(a.latitude, a.longitude, pickup_lat, pickup_lng))


@extend_schema(tags=[T_AMBULANCE], summary="Ambulance fare estimate", responses={200: AmbulanceQuoteSerializer}, parameters=[
    OpenApiParameter("pickup_lat", OpenApiTypes.NUMBER, required=True),
    OpenApiParameter("pickup_lng", OpenApiTypes.NUMBER, required=True),
    OpenApiParameter("hospital", OpenApiTypes.INT, description="Destination hospital id (from nearest_hospitals)."),
    OpenApiParameter("destination_lat", OpenApiTypes.NUMBER), OpenApiParameter("destination_lng", OpenApiTypes.NUMBER),
])
class AmbulanceQuoteView(APIView):
    """Pickup only → nearest hospitals. With a destination → fare and arrival time for each ambulance type."""

    permission_classes = [AllowAny]

    def get(self, request):
        p = request.query_params
        plat, plng = _float(p.get("pickup_lat")), _float(p.get("pickup_lng"))
        if plat is None or plng is None:
            raise ValidationError({"pickup_lat": "pickup_lat and pickup_lng are required."})
        hospitals = Hospital.objects.filter(is_active=True, latitude__isnull=False)
        nearest = sorted(
            ({"id": h.pk, "name": h.name, "address": h.address, "emergency_available": h.emergency_available,
              "latitude": float(h.latitude), "longitude": float(h.longitude),
              "distance_km": road_km(plat, plng, h.latitude, h.longitude)} for h in hospitals),
            key=lambda h: h["distance_km"])[:8]
        dlat, dlng = _float(p.get("destination_lat")), _float(p.get("destination_lng"))
        if p.get("hospital"):
            if not p["hospital"].isdigit():
                raise ValidationError({"hospital": "Send the hospital id as a number."})
            h = hospitals.filter(pk=p["hospital"]).first()
            if h:
                dlat, dlng = float(h.latitude), float(h.longitude)
        result = {"nearest_hospitals": nearest, "night_pricing": is_night(), "trip_km": None, "trip_minutes": None, "options": []}
        if dlat is not None and dlng is not None:
            trip_km = road_km(plat, plng, dlat, dlng)
            free = _free_ambulances(plat, plng)
            for kind, label in Ambulance.Type.choices:
                best = next((a for a in free if a.type == kind), None)
                result["options"].append({
                    "type": kind, "label": label, "available": best is not None,
                    "eta_minutes": eta_minutes(road_km(best.latitude, best.longitude, plat, plng)) if best else None,
                    "fare": quote_fare(best, trip_km)["total"] if best else None,
                })
            result.update(trip_km=trip_km, trip_minutes=travel_minutes(trip_km))
        return Response(AmbulanceQuoteSerializer(result).data)


@extend_schema_view(
    list=extend_schema(tags=[T_AMBULANCE], summary="My ambulance requests"),
    retrieve=extend_schema(tags=[T_AMBULANCE], summary="Track an ambulance request",
                           description="Poll every 5–10 s while active: ambulance position, driver, status and ETA."),
    create=extend_schema(tags=[T_AMBULANCE], summary="Request an ambulance", request=AmbulanceRequestSerializer,
                         responses={201: AppAmbulanceTripSerializer, 409: DetailSerializer},
                         description="Sends the nearest free ambulance (of `ambulance_type`, if given) straight away.",
                         examples=[OpenApiExample("Request", request_only=True, value={
                             "pickup_lat": "23.757700", "pickup_lng": "90.389700", "pickup_address": "House 7, Road 2, Farmgate",
                             "destination_hospital": 1, "ambulance_type": "als", "notes": "Needs oxygen, 3rd floor"})]),
)
class AmbulanceRequestViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    permission_classes = [IsAuthenticated]
    serializer_class = AppAmbulanceTripSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return AmbulanceTrip.objects.none()
        return AmbulanceTrip.objects.filter(requested_by=self.request.user).select_related("ambulance").order_by("-created_at")

    def create(self, request, *args, **kwargs):
        serializer = AmbulanceRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        d = serializer.validated_data
        validate_coordinates({"latitude": d["pickup_lat"], "longitude": d["pickup_lng"]})
        hospital, dlat, dlng = _destination(d)
        if AmbulanceTrip.objects.filter(requested_by=request.user, status__in=AmbulanceTrip.ACTIVE).exists():
            return Response({"detail": "You already have an active ambulance request."}, status=status.HTTP_400_BAD_REQUEST)
        phone = (d.get("contact_phone") or request.user.phone or "").strip()
        if not phone:
            raise ValidationError({"contact_phone": "Add a phone number the crew can call."})
        patient = patient_for(request.user)
        for ambulance in _free_ambulances(d["pickup_lat"], d["pickup_lng"], d.get("ambulance_type") or None):
            try:
                trip = create_trip(
                    ambulance=ambulance, patient=patient,
                    patient_name=(d.get("patient_name") or request.user.full_name or request.user.email).strip(),
                    contact_phone=phone, pickup_lat=d["pickup_lat"], pickup_lng=d["pickup_lng"],
                    pickup_address=d.get("pickup_address", ""), destination_hospital=hospital,
                    destination_address=d.get("destination_address", ""), destination_lat=dlat, destination_lng=dlng,
                    notes=d.get("notes", ""), requested_by=request.user,
                )
            except DispatchError:
                continue  # taken a moment ago; try the next nearest
            return Response(AppAmbulanceTripSerializer(trip).data, status=status.HTTP_201_CREATED)
        return Response({"detail": "No ambulance is free nearby right now. Please try again in a few minutes or call the hospital."},
                        status=status.HTTP_409_CONFLICT)

    @extend_schema(tags=[T_AMBULANCE], summary="Cancel an ambulance request", request=None,
                   responses={200: AppAmbulanceTripSerializer, 400: DetailSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """Possible until the patient is picked up."""
        trip = self.get_object()
        if trip.status != AmbulanceTrip.Status.DISPATCHED:
            return Response({"detail": "This request can no longer be cancelled."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            trip = cancel_trip(trip)
        except DispatchError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(AppAmbulanceTripSerializer(trip).data)

