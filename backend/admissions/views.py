from datetime import timedelta

import django_filters
from django.db import transaction
from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Q
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from audit.mixins import AuditedViewSetMixin
from audit.models import AuditLog
from audit.services import log_action
from hms.models import Patient

from . import services
from .models import ICU_WARD_TYPES, Admission, Bed, BedAssignment, Ward
from .serializers import (
    AdmissionSerializer, AdmitSerializer, BedAssignmentSerializer, BedSerializer, DischargeSerializer,
    TransferSerializer, WardSerializer,
)


def occupants_by_bed(bed_ids=None):
    """{bed_id: occupant summary} for beds with an open stay."""
    qs = BedAssignment.objects.filter(ended_at__isnull=True).select_related(
        "admission", "admission__patient", "admission__doctor")
    if bed_ids is not None:
        qs = qs.filter(bed_id__in=bed_ids)
    now = timezone.localdate()
    out = {}
    for s in qs:
        a = s.admission
        out[s.bed_id] = {
            "admission_id": a.pk, "admission_no": a.admission_no, "patient_id": a.patient_id,
            "patient_name": a.patient.full_name, "mrn": a.patient.mrn, "gender": a.patient.gender, "age": a.patient.age,
            "doctor_name": a.doctor.full_name, "admitted_at": a.admitted_at,
            "days": max(1, (now - timezone.localtime(a.admitted_at).date()).days or 1),
            "admission_type": a.admission_type,
        }
    return out


# ============================================================================ wards & beds
class WardViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    serializer_class = WardSerializer
    filterset_fields = ["ward_type", "is_active", "department", "gender"]
    search_fields = ["name", "code", "floor"]
    pagination_class = None
    audit_module = "admissions"
    rbac_perms = {"read": "admissions.view", "*": "wards.manage"}

    def get_queryset(self):
        beds = Q(beds__is_active=True)
        return Ward.objects.select_related("department").annotate(
            total_beds=Count("beds", filter=beds),
            occupied=Count("beds", filter=beds & Q(beds__status=Bed.Status.OCCUPIED)),
            available=Count("beds", filter=beds & Q(beds__status=Bed.Status.AVAILABLE)),
            cleaning=Count("beds", filter=beds & Q(beds__status=Bed.Status.CLEANING)),
            out_of_service=Count("beds", filter=beds & Q(beds__status=Bed.Status.MAINTENANCE)),
        ).order_by("name")

    def destroy(self, request, *args, **kwargs):
        ward = self.get_object()
        if BedAssignment.objects.filter(bed__ward=ward).exists():
            return Response({"detail": "This ward has admission history. Deactivate it instead."}, status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            ward.beds.all().delete()
            return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"])
    def add_beds(self, request, pk=None):
        """Create several beds at once. Body: {"count": 10, "prefix": "A-", "start": 1, "bed_type": "standard"}."""
        ward = self.get_object()
        try:
            count = int(request.data.get("count", 0))
            start = int(request.data.get("start", 1))
        except (TypeError, ValueError):
            raise ValidationError({"count": "Send whole numbers."})
        if not 1 <= count <= 100:
            raise ValidationError({"count": "Add between 1 and 100 beds at a time."})
        prefix = str(request.data.get("prefix", ""))[:10]
        bed_type = request.data.get("bed_type") or ("icu" if ward.is_icu else "standard")
        if bed_type not in Bed.Type.values:
            raise ValidationError({"bed_type": "Unknown bed type."})
        existing = set(ward.beds.values_list("number", flat=True))
        numbers = [f"{prefix}{start + i:02d}" for i in range(count)]
        clash = [n for n in numbers if n in existing]
        if clash:
            raise ValidationError({"start": f"Bed numbers already used: {', '.join(clash[:5])}"})
        Bed.objects.bulk_create([Bed(ward=ward, number=n, bed_type=bed_type) for n in numbers])
        log_action(request, AuditLog.Action.CREATE, ward, module="admissions", message=f"Added {count} beds ({numbers[0]}–{numbers[-1]})")
        return Response({"created": count}, status=status.HTTP_201_CREATED)


class BedViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    serializer_class = BedSerializer
    filterset_fields = ["ward", "status", "bed_type", "is_active"]
    search_fields = ["number", "ward__name", "features"]
    pagination_class = None
    audit_module = "admissions"
    rbac_perms = {"read": "admissions.view", "set_status": "admissions.manage", "board": "admissions.view", "*": "wards.manage"}

    def get_queryset(self):
        qs = Bed.objects.select_related("ward").order_by("ward__name", "number")
        if self.request.query_params.get("available") in ("1", "true"):
            qs = qs.filter(is_active=True, ward__is_active=True, status__in=services.OPEN_BED_STATUSES)
        if self.request.query_params.get("icu") in ("1", "true"):
            qs = qs.filter(ward__ward_type__in=ICU_WARD_TYPES)
        return qs

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        if self.action in ("list", "retrieve"):
            ctx["occupants"] = occupants_by_bed()
        return ctx

    def destroy(self, request, *args, **kwargs):
        bed = self.get_object()
        if bed.assignments.exists():
            return Response({"detail": "This bed has admission history. Mark it out of service instead."}, status=status.HTTP_400_BAD_REQUEST)
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"])
    def set_status(self, request, pk=None):
        """Housekeeping: cleaning → available, out of service, reserved. Occupancy changes only through admissions."""
        bed = self.get_object()
        new = request.data.get("status")
        allowed = {Bed.Status.AVAILABLE, Bed.Status.CLEANING, Bed.Status.MAINTENANCE, Bed.Status.RESERVED}
        if new not in allowed:
            raise ValidationError({"status": "Choose available, cleaning, reserved or out of service."})
        with transaction.atomic():
            bed = Bed.objects.select_for_update().get(pk=bed.pk)
            if bed.status == Bed.Status.OCCUPIED or bed.assignments.filter(ended_at__isnull=True).exists():
                raise ValidationError({"status": "This bed is occupied. Transfer or discharge the patient first."})
            old = bed.status
            bed.status = new
            bed.save(update_fields=["status", "updated_at"])
            log_action(request, AuditLog.Action.STATUS, bed, module="admissions", changes={"status": [old, new]})
        return Response(BedSerializer(bed, context={"occupants": {}}).data)

    @action(detail=False, methods=["get"])
    def board(self, request):
        """Every active ward with its beds and current occupants, for the bed board."""
        wards = Ward.objects.filter(is_active=True).select_related("department").order_by("name")
        if request.query_params.get("icu") in ("1", "true"):
            wards = wards.filter(ward_type__in=ICU_WARD_TYPES)
        beds = Bed.objects.filter(ward__in=wards, is_active=True).select_related("ward").order_by("number")
        occupants = occupants_by_bed([b.pk for b in beds])
        by_ward = {}
        for b in beds:
            by_ward.setdefault(b.ward_id, []).append(BedSerializer(b, context={"occupants": occupants}).data)
        return Response([
            {**WardSerializer(w).data, "beds": by_ward.get(w.pk, []),
             "total_beds": len(by_ward.get(w.pk, [])),
             "occupied": sum(1 for b in by_ward.get(w.pk, []) if b["status"] == Bed.Status.OCCUPIED),
             "available": sum(1 for b in by_ward.get(w.pk, []) if b["status"] == Bed.Status.AVAILABLE)}
            for w in wards
        ])


# ============================================================================ admissions
class AdmissionFilter(django_filters.FilterSet):
    date_from = django_filters.DateFilter(field_name="admitted_at", lookup_expr="date__gte")
    date_to = django_filters.DateFilter(field_name="admitted_at", lookup_expr="date__lte")
    ward = django_filters.NumberFilter(field_name="current_bed__ward")
    icu = django_filters.BooleanFilter(method="filter_icu")
    mine = django_filters.BooleanFilter(method="filter_mine")
    past = django_filters.BooleanFilter(method="filter_past")

    class Meta:
        model = Admission
        fields = ["status", "admission_type", "doctor", "patient", "department", "discharge_type"]

    def filter_icu(self, qs, name, value):
        cond = Q(current_bed__ward__ward_type__in=ICU_WARD_TYPES)
        return qs.filter(cond) if value else qs.exclude(cond)

    def filter_mine(self, qs, name, value):
        return qs.filter(doctor__user=self.request.user) if value else qs

    def filter_past(self, qs, name, value):
        """Finished stays (discharged or deceased); cancelled admissions are left out."""
        return qs.filter(status__in=[Admission.Status.DISCHARGED, Admission.Status.DECEASED]) if value else qs


class AdmissionViewSet(AuditedViewSetMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin,
                       viewsets.GenericViewSet):
    serializer_class = AdmissionSerializer
    filterset_class = AdmissionFilter
    search_fields = ["admission_no", "patient__first_name", "patient__last_name", "patient__mrn", "patient__phone",
                     "doctor__first_name", "doctor__last_name", "reason", "diagnosis"]
    ordering_fields = ["admitted_at", "discharged_at", "expected_discharge"]
    audit_module = "admissions"
    rbac_perms = {"read": "admissions.view", "stats": "admissions.view", "charges": "admissions.view", "*": "admissions.manage"}

    def get_queryset(self):
        return Admission.objects.select_related(
            "patient", "doctor", "doctor__department", "department", "current_bed", "current_bed__ward",
            "created_by", "discharged_by",
        )

    def create(self, request, *args, **kwargs):
        body = AdmitSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        data = dict(body.validated_data)
        new_patient = data.pop("new_patient", None)
        patient = data.pop("patient", None)
        with transaction.atomic():
            if patient is None:
                age = new_patient.pop("age_years", None)
                if age is not None:
                    today = timezone.localdate()
                    new_patient["date_of_birth"] = today.replace(year=today.year - age, month=1, day=1)
                patient = Patient.objects.create(created_by=request.user, **new_patient)
                log_action(request, AuditLog.Action.CREATE, patient, module="patients", message="Registered during emergency admission")
            admission = services.admit(patient=patient, doctor=data.pop("doctor"), bed_id=data.pop("bed").pk,
                                       user=request.user, **data)
            log_action(request, AuditLog.Action.CREATE, admission, module="admissions",
                       message=f"Admitted to {admission.current_bed} ({admission.get_admission_type_display()})")
        return Response(self.get_serializer(admission).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def transfer(self, request, pk=None):
        body = TransferSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        admission = self.get_object()
        old = str(admission.current_bed or "—")
        admission = services.transfer(admission, bed_id=body.validated_data["bed"].pk, user=request.user,
                                      notes=body.validated_data.get("notes", ""))
        log_action(request, AuditLog.Action.UPDATE, admission, module="admissions", message="Bed transfer",
                   changes={"bed": [old, str(admission.current_bed)]})
        return Response(self.get_serializer(self.get_queryset().get(pk=admission.pk)).data)

    @action(detail=True, methods=["post"])
    def discharge(self, request, pk=None):
        body = DischargeSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        data = dict(body.validated_data)
        admission = services.discharge(self.get_object(), user=request.user, discharge_type=data.pop("discharge_type"),
                                       when=data.pop("discharged_at", None), **data)
        log_action(request, AuditLog.Action.STATUS, admission, module="admissions",
                   changes={"status": ["admitted", admission.status]}, message=f"Discharged: {admission.get_discharge_type_display()}")
        return Response(self.get_serializer(self.get_queryset().get(pk=admission.pk)).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        reason = str(request.data.get("reason", ""))[:200]
        admission = services.cancel(self.get_object(), user=request.user, reason=reason)
        log_action(request, AuditLog.Action.STATUS, admission, module="admissions",
                   changes={"status": ["admitted", "cancelled"]}, message=reason or "Admission cancelled")
        return Response(self.get_serializer(admission).data)

    @action(detail=True, methods=["get"])
    def charges(self, request, pk=None):
        """Bed stays and bed charges for this admission (used by billing)."""
        admission = self.get_object()
        charges = services.bed_charges(admission)
        stays = BedAssignmentSerializer(admission.bed_assignments.select_related("bed", "bed__ward", "moved_by"), many=True).data
        return Response({"stays": stays, "lines": charges["lines"], "total": charges["total"], "days": charges["days"]})

    @action(detail=False, methods=["get"])
    def stats(self, request):
        today = timezone.localdate()
        beds = Bed.objects.filter(is_active=True, ward__is_active=True)
        icu_beds = beds.filter(ward__ward_type__in=ICU_WARD_TYPES)
        total, occupied = beds.count(), beds.filter(status=Bed.Status.OCCUPIED).count()
        icu_total, icu_occupied = icu_beds.count(), icu_beds.filter(status=Bed.Status.OCCUPIED).count()
        adm = Admission.objects.exclude(status=Admission.Status.CANCELLED)
        finished = adm.filter(discharged_at__isnull=False, discharged_at__date__gte=today - timedelta(days=30))
        avg_stay = finished.annotate(stay=ExpressionWrapper(F("discharged_at") - F("admitted_at"), output_field=DurationField())).aggregate(v=Avg("stay"))["v"]
        return Response({
            "admitted": adm.filter(status=Admission.Status.ADMITTED).count(),
            "admitted_today": adm.filter(admitted_at__date=today).count(),
            "emergency_today": adm.filter(admitted_at__date=today, admission_type=Admission.Type.EMERGENCY).count(),
            "discharged_today": adm.filter(discharged_at__date=today).count(),
            "due_today": adm.filter(status=Admission.Status.ADMITTED, expected_discharge__lte=today).count(),
            "beds_total": total, "beds_occupied": occupied,
            "beds_available": beds.filter(status=Bed.Status.AVAILABLE).count(),
            "beds_cleaning": beds.filter(status=Bed.Status.CLEANING).count(),
            "occupancy_rate": round(100 * occupied / total, 1) if total else 0,
            "icu_total": icu_total, "icu_occupied": icu_occupied,
            "icu_occupancy_rate": round(100 * icu_occupied / icu_total, 1) if icu_total else 0,
            "avg_length_of_stay_days": round(avg_stay.total_seconds() / 86400, 1) if avg_stay else None,
            "by_ward": list(
                Ward.objects.filter(is_active=True).annotate(
                    total=Count("beds", filter=Q(beds__is_active=True)),
                    occupied=Count("beds", filter=Q(beds__is_active=True, beds__status=Bed.Status.OCCUPIED)),
                ).values("id", "name", "ward_type", "total", "occupied").order_by("name")
            ),
        })
