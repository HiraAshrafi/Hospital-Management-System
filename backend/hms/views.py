from datetime import date, timedelta

import django_filters
from django.db import transaction
from django.db.models import Count, Exists, Max, OuterRef, Q
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from audit.mixins import AuditedViewSetMixin
from audit.models import AuditLog
from audit.services import log_action
from core.files import serve_private_file
from core.permissions import has_perm_code

from .analytics import department_analytics, doctor_performance, doctors_table, period_range
from .models import (
    Appointment, Department, Doctor, DoctorLeave, MedicalCondition, MedicalHistoryEntry, Patient, PatientAllergy,
    PatientDocument,
)
from .serializers import (
    AppointmentSerializer, CancelSerializer, DepartmentSerializer, DoctorLeaveSerializer, DoctorSerializer,
    MedicalConditionSerializer, MedicalHistoryEntrySerializer, PatientAllergySerializer, PatientDocumentSerializer,
    PatientSerializer, RescheduleSerializer, slots_for,
)
from .services import notify_appointment

S = Appointment.Status


# ============================================================================ departments
class DepartmentViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    rbac_perms = {"read": "departments.view", "*": "departments.manage"}
    audit_module = "departments"
    serializer_class = DepartmentSerializer
    filterset_fields = ["is_active"]
    search_fields = ["name", "code", "location"]
    ordering_fields = ["name", "doctor_count", "created_at"]

    def get_queryset(self):
        return (
            Department.objects.select_related("head", "head__department")
            .annotate(doctor_count=Count("doctors", filter=Q(doctors__deleted_at__isnull=True), distinct=True))
            .order_by("name")  # Meta.ordering is dropped on GROUP BY querysets
        )

    @action(detail=True, methods=["post"])
    def assign_doctors(self, request, pk=None):
        """Move doctors into this department. Body: {"doctors": [ids]}."""
        department = self.get_object()
        ids = request.data.get("doctors", [])
        if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
            raise ValidationError({"doctors": "Send a list of doctor ids."})
        doctors = list(Doctor.objects.filter(pk__in=ids))
        with transaction.atomic():
            for d in doctors:
                old = d.department_id
                if old == department.pk:
                    continue
                Department.objects.filter(pk=old, head=d).update(head=None)  # no longer head of the old one
                d.department = department
                d.save(update_fields=["department", "updated_at"])
                log_action(request, AuditLog.Action.UPDATE, d, module="doctors", changes={"department": [old, department.pk]})
        return Response({"assigned": len(doctors)})

    @action(detail=True, methods=["get"])
    def analytics(self, request, pk=None):
        start, end, key = period_range(request)
        row = department_analytics(start, end, department=self.get_object())[0]
        return Response({"period": key, "start": start, "end": end, **row})

    @extend_schema(operation_id="departments_analytics_list")
    @action(detail=False, methods=["get"], url_path="analytics")
    def analytics_all(self, request):
        start, end, key = period_range(request)
        return Response({"period": key, "start": start, "end": end, "results": department_analytics(start, end)})


# ============================================================================ doctors
class DoctorViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    rbac_perms = {"read": "doctors.view", "create": "doctors.manage", "update": "doctors.manage",
                  "delete": "doctors.delete", "restore": "doctors.delete"}
    audit_module = "doctors"
    serializer_class = DoctorSerializer
    filterset_fields = ["department", "is_active", "gender"]
    search_fields = ["first_name", "last_name", "specialization", "designation", "chamber", "email", "phone", "registration_no"]
    ordering_fields = ["first_name", "experience_years", "consultation_fee", "created_at", "upcoming_appointments"]

    def get_queryset(self):
        today = timezone.localdate()
        upcoming = Q(appointments__status=S.SCHEDULED, appointments__date__gte=today)
        base = Doctor.all_objects if self.request.query_params.get("archived") in ("1", "true") else Doctor.objects
        qs = base.all()
        if self.request.query_params.get("archived") in ("1", "true"):
            qs = qs.filter(deleted_at__isnull=False)
        if self.request.query_params.get("mine") in ("1", "true"):
            qs = qs.filter(user=self.request.user)
        return (
            qs.select_related("department", "user")
            .prefetch_related("schedules")
            .annotate(upcoming_appointments=Count("appointments", filter=upcoming))
            .order_by("first_name", "last_name")
        )

    def destroy(self, request, *args, **kwargs):
        doctor = self.get_object()
        upcoming = doctor.appointments.filter(status=S.SCHEDULED, date__gte=timezone.localdate()).count()
        if upcoming:
            return Response({"detail": f"Dr. {doctor.full_name} has {upcoming} upcoming appointment(s). "
                                       "Cancel or move them before archiving."}, status=status.HTTP_400_BAD_REQUEST)
        self.perform_destroy(doctor)  # archives (soft delete) and writes the audit entry
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"])
    def restore(self, request, pk=None):
        doctor = Doctor.all_objects.filter(pk=pk, deleted_at__isnull=False).first()
        if doctor is None:
            return Response({"detail": "Archived doctor not found."}, status=status.HTTP_404_NOT_FOUND)
        doctor.restore()
        log_action(request, AuditLog.Action.RESTORE, doctor, module="doctors")
        return Response(DoctorSerializer(doctor, context=self.get_serializer_context()).data)

    @action(detail=True, methods=["get"])
    def availability(self, request, pk=None):
        """Free and booked slots on ?date=YYYY-MM-DD (respects weekly schedule and leave)."""
        doctor = self.get_object()
        try:
            day = date.fromisoformat(request.query_params.get("date", ""))
        except ValueError:
            raise ValidationError({"date": "Send date as YYYY-MM-DD."})
        return Response({"date": day, **slots_for(doctor, day)})

    @action(detail=True, methods=["get"])
    def performance(self, request, pk=None):
        start, end, key = period_range(request)
        return Response({"period": key, "start": start, "end": end, **doctor_performance(self.get_object(), start, end)})

    @extend_schema(operation_id="doctors_performance_list")
    @action(detail=False, methods=["get"], url_path="performance")
    def performance_all(self, request):
        start, end, key = period_range(request)
        return Response({"period": key, "start": start, "end": end,
                         "results": doctors_table(start, end, request.query_params.get("department") or None)})


class DoctorLeaveViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    rbac_perms = {"read": "doctors.view", "*": "doctors.manage"}
    audit_module = "doctors"
    serializer_class = DoctorLeaveSerializer
    filterset_fields = ["doctor"]
    pagination_class = None

    def get_queryset(self):
        qs = DoctorLeave.objects.select_related("doctor")
        if self.request.query_params.get("upcoming") in ("1", "true"):
            qs = qs.filter(end_date__gte=timezone.localdate())
        return qs

    def _save_create(self, serializer):
        serializer.save(created_by=self.request.user)


# ============================================================================ patients
class PatientFilter(django_filters.FilterSet):
    registered_from = django_filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    registered_to = django_filters.DateFilter(field_name="created_at", lookup_expr="date__lte")
    age_min = django_filters.NumberFilter(method="filter_age_min")
    age_max = django_filters.NumberFilter(method="filter_age_max")
    city = django_filters.CharFilter(field_name="city", lookup_expr="icontains")
    has_upcoming = django_filters.BooleanFilter(method="filter_has_upcoming")

    class Meta:
        model = Patient
        fields = ["gender", "blood_group", "is_active", "marital_status"]

    @staticmethod
    def _years_ago(years):
        """Today's date `years` ago (29 Feb → 28 Feb in non-leap years)."""
        if not 0 <= years <= 200:
            raise ValidationError({"age": "Age must be between 0 and 150."})
        today = timezone.localdate()
        try:
            return today.replace(year=today.year - years)
        except ValueError:
            return today.replace(year=today.year - years, day=28)

    def filter_age_min(self, qs, name, value):
        return qs.filter(date_of_birth__lte=self._years_ago(int(value)))

    def filter_age_max(self, qs, name, value):
        return qs.filter(date_of_birth__gt=self._years_ago(int(value) + 1))

    def filter_has_upcoming(self, qs, name, value):
        cond = Q(appointments__status=S.SCHEDULED, appointments__date__gte=timezone.localdate())
        return qs.filter(cond).distinct() if value else qs.exclude(cond)


class PatientViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    rbac_perms = {"read": "patients.view", "create": "patients.create", "update": "patients.update",
                  "delete": "patients.delete", "restore": "patients.delete", "summary": "patients.view"}
    audit_module = "patients"
    serializer_class = PatientSerializer
    filterset_class = PatientFilter
    search_fields = ["mrn", "first_name", "last_name", "phone", "alternate_phone", "email", "city", "national_id"]
    ordering_fields = ["created_at", "first_name", "last_visit", "appointment_count"]

    def get_queryset(self):
        archived = self.request.query_params.get("archived") in ("1", "true")
        if archived and not has_perm_code(self.request.user, "patients.delete"):
            raise PermissionDenied("Viewing archived patients needs the archive permission.")
        qs = Patient.all_objects.filter(deleted_at__isnull=False) if archived else Patient.objects.all()
        completed = Q(appointments__status=S.COMPLETED)
        qs = qs.annotate(
            appointment_count=Count("appointments", distinct=True),
            last_visit=Max("appointments__date", filter=completed),
        ).prefetch_related("allergy_records")
        admitted = self._admitted_subquery()
        if admitted is not None:
            qs = qs.annotate(is_admitted=Exists(admitted))
            status_filter = self.request.query_params.get("status")
            if status_filter == "admitted":
                qs = qs.filter(is_admitted=True)
        return qs.order_by("-created_at")

    def _admitted_subquery(self):
        try:
            from admissions.models import Admission
        except ImportError:  # admissions module not installed yet
            return None
        return Admission.objects.filter(patient=OuterRef("pk"), status=Admission.Status.ADMITTED)

    def _save_create(self, serializer):
        serializer.save(created_by=self.request.user)

    def destroy(self, request, *args, **kwargs):
        patient = self.get_object()
        upcoming = patient.appointments.filter(status=S.SCHEDULED, date__gte=timezone.localdate()).count()
        if upcoming:
            return Response({"detail": f"{patient.full_name} has {upcoming} upcoming appointment(s). "
                                       "Cancel them before archiving the record."}, status=status.HTTP_400_BAD_REQUEST)
        self.perform_destroy(patient)  # archives (soft delete) and writes the audit entry
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"])
    def restore(self, request, pk=None):
        patient = Patient.all_objects.filter(pk=pk, deleted_at__isnull=False).first()
        if patient is None:
            return Response({"detail": "Archived patient not found."}, status=status.HTTP_404_NOT_FOUND)
        patient.restore()
        log_action(request, AuditLog.Action.RESTORE, patient, module="patients")
        return Response({"restored": True})

    @action(detail=True, methods=["get"])
    def summary(self, request, pk=None):
        """Profile overview: next appointment, visit counts, doctors seen and (if allowed) medical summary."""
        patient = self.get_object()
        today = timezone.localdate()
        appts = patient.appointments.select_related("doctor", "doctor__department")
        nxt = appts.filter(status=S.SCHEDULED, date__gte=today).order_by("date", "time").first()
        data = {
            "visits": appts.filter(status=S.COMPLETED).count(),
            "upcoming": appts.filter(status=S.SCHEDULED, date__gte=today).count(),
            "cancelled": appts.filter(status__in=[S.CANCELLED, S.NO_SHOW]).count(),
            "next_appointment": AppointmentSerializer(nxt).data if nxt else None,
            "doctors_seen": list(
                appts.filter(status=S.COMPLETED).values("doctor", "doctor__first_name", "doctor__last_name")
                .annotate(visits=Count("id"), last=Max("date")).order_by("-last")[:6]
            ),
        }
        try:
            from admissions.models import Admission
        except ImportError:  # pragma: no cover
            Admission = None
        if Admission is not None:
            cur = (Admission.objects.filter(patient=patient, status=Admission.Status.ADMITTED)
                   .select_related("current_bed__ward", "doctor").first())
            data["admissions"] = Admission.objects.filter(patient=patient).exclude(status=Admission.Status.CANCELLED).count()
            data["current_admission"] = cur and {
                "id": cur.pk, "admission_no": cur.admission_no, "admitted_at": cur.admitted_at,
                "bed": str(cur.current_bed) if cur.current_bed_id else "", "doctor": cur.doctor.full_name,
                "is_icu": bool(cur.current_bed_id and cur.current_bed.ward.is_icu), "reason": cur.reason,
            }
        if has_perm_code(request.user, "patients.view_medical"):
            data["medical"] = {
                "allergies": PatientAllergySerializer(patient.allergy_records.all(), many=True).data,
                "active_conditions": MedicalConditionSerializer(
                    patient.conditions.exclude(status="resolved"), many=True).data,
                "documents": patient.documents.count(),
                "history_entries": patient.history_entries.count(),
            }
            log_action(request, AuditLog.Action.VIEW, patient, module="patients", message="Opened medical summary")
        return Response(data)


class PatientRecordViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    """Base for a patient's medical records. Always filtered by ?patient=<id>."""

    audit_module = "patients"
    pagination_class = None
    rbac_perms = {"read": "patients.view_medical", "*": "patients.update"}
    model = None

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):  # API docs generation
            return self.model.objects.none()
        qs = self.model.objects.select_related("patient")
        patient = self.request.query_params.get("patient")
        if self.action == "list":
            if not patient:
                raise ValidationError({"patient": "Add ?patient=<id>."})
            qs = qs.filter(patient_id=patient)
        return qs

    def _save_create(self, serializer):
        if serializer.validated_data["patient"].deleted_at:
            raise ValidationError({"patient": "This patient record is archived."})
        serializer.save(recorded_by=self.request.user)


class PatientAllergyViewSet(PatientRecordViewSet):
    model = PatientAllergy
    serializer_class = PatientAllergySerializer


class MedicalConditionViewSet(PatientRecordViewSet):
    model = MedicalCondition
    serializer_class = MedicalConditionSerializer


class MedicalHistoryViewSet(PatientRecordViewSet):
    model = MedicalHistoryEntry
    serializer_class = MedicalHistoryEntrySerializer
    filterset_fields = ["category"]


class PatientDocumentViewSet(AuditedViewSetMixin, mixins.ListModelMixin, mixins.CreateModelMixin,
                             mixins.DestroyModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    audit_module = "patients"
    serializer_class = PatientDocumentSerializer
    pagination_class = None
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    filterset_fields = ["category"]
    rbac_perms = {"read": "patients.view_medical", "download": "patients.view_medical", "*": "patients.update"}

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):  # API docs generation
            return PatientDocument.objects.none()
        qs = PatientDocument.objects.select_related("patient", "uploaded_by")
        if self.action == "list":
            patient = self.request.query_params.get("patient")
            if not patient:
                raise ValidationError({"patient": "Add ?patient=<id>."})
            qs = qs.filter(patient_id=patient)
        return qs

    def _save_create(self, serializer):
        if serializer.validated_data["patient"].deleted_at:
            raise ValidationError({"patient": "This patient record is archived."})
        serializer.save(uploaded_by=self.request.user)

    @action(detail=True, methods=["get"])
    def download(self, request, pk=None):
        doc = self.get_object()
        log_action(request, AuditLog.Action.DOWNLOAD, doc, module="patients",
                   message=f"Downloaded document for {doc.patient.mrn}")
        return serve_private_file(doc.file, f"{doc.patient.mrn}-{doc.title}"[:80])


# ============================================================================ appointments
class AppointmentFilter(django_filters.FilterSet):
    date_from = django_filters.DateFilter(field_name="date", lookup_expr="gte")
    date_to = django_filters.DateFilter(field_name="date", lookup_expr="lte")
    department = django_filters.NumberFilter(field_name="doctor__department")
    # "today" / "upcoming" / "past", worked out with the server's date so it matches the dashboard.
    when = django_filters.CharFilter(method="filter_when")
    mine = django_filters.BooleanFilter(method="filter_mine")

    class Meta:
        model = Appointment
        fields = ["status", "type", "doctor", "patient", "date"]

    def filter_when(self, queryset, name, value):
        today = timezone.localdate()
        if value == "today":
            return queryset.filter(date=today)
        if value == "upcoming":
            return queryset.filter(date__gt=today)
        if value == "past":
            return queryset.filter(date__lt=today)
        if value == "week":
            return queryset.filter(date__gte=today, date__lt=today + timedelta(days=7))
        return queryset

    def filter_mine(self, queryset, name, value):
        return queryset.filter(doctor__user=self.request.user) if value else queryset


class AppointmentViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    rbac_perms = {"read": "appointments.view", "create": "appointments.create", "update": "appointments.update",
                  "delete": "appointments.delete", "reschedule": "appointments.update", "cancel": "appointments.cancel"}
    audit_module = "appointments"
    serializer_class = AppointmentSerializer
    filterset_class = AppointmentFilter
    search_fields = ["patient__first_name", "patient__last_name", "patient__mrn", "patient__phone",
                     "doctor__first_name", "doctor__last_name", "reason"]
    ordering_fields = ["date", "time", "created_at", "status"]

    def get_queryset(self):
        return Appointment.objects.select_related("patient", "doctor", "doctor__department", "cancelled_by")

    def _save_create(self, serializer):
        serializer.save(created_by=self.request.user)
        notify_appointment(serializer.instance, "booked", actor=self.request.user)

    def _save_update(self, serializer):
        new_status = serializer.validated_data.get("status")
        if new_status == S.CANCELLED and serializer.instance.status != S.CANCELLED:
            if not has_perm_code(self.request.user, "appointments.cancel"):
                raise PermissionDenied("Your role can't cancel appointments.")
            serializer.save(cancelled_at=timezone.now(), cancelled_by=self.request.user)
            notify_appointment(serializer.instance, "cancelled", actor=self.request.user)
            return
        serializer.save()

    @action(detail=True, methods=["post"])
    def reschedule(self, request, pk=None):
        """Move a scheduled appointment to a new date/time (and optionally another doctor)."""
        appointment = self.get_object()
        if appointment.status != S.SCHEDULED:
            return Response({"detail": "Only scheduled appointments can be rescheduled."}, status=status.HTTP_400_BAD_REQUEST)
        body = RescheduleSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        data = body.validated_data
        old = {"date": appointment.date.isoformat(), "time": appointment.time.strftime("%H:%M"), "doctor": appointment.doctor_id}
        changes = {"date": data["date"], "time": data["time"]}
        if data.get("doctor"):
            changes["doctor"] = data["doctor"]
        serializer = AppointmentSerializer(appointment, data=changes, partial=True, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            serializer.save(reschedule_count=appointment.reschedule_count + 1)
            appointment.refresh_from_db()
            log_action(request, AuditLog.Action.UPDATE, appointment, module="appointments",
                       message=f"Rescheduled{': ' + data['reason'] if data.get('reason') else ''}",
                       changes={"date": [old["date"], appointment.date.isoformat()],
                                "time": [old["time"], appointment.time.strftime("%H:%M")],
                                **({"doctor": [old["doctor"], appointment.doctor_id]} if old["doctor"] != appointment.doctor_id else {})})
            notify_appointment(appointment, "rescheduled", actor=request.user, note=data.get("reason", ""))
        return Response(AppointmentSerializer(appointment, context=self.get_serializer_context()).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        appointment = self.get_object()
        if appointment.status != S.SCHEDULED:
            return Response({"detail": "Only scheduled appointments can be cancelled."}, status=status.HTTP_400_BAD_REQUEST)
        body = CancelSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        reason = body.validated_data.get("reason", "")
        with transaction.atomic():
            appointment.status = S.CANCELLED
            appointment.cancel_reason = reason
            appointment.cancelled_at = timezone.now()
            appointment.cancelled_by = request.user
            appointment.save(update_fields=["status", "cancel_reason", "cancelled_at", "cancelled_by", "updated_at"])
            log_action(request, AuditLog.Action.STATUS, appointment, module="appointments",
                       changes={"status": [S.SCHEDULED, S.CANCELLED]}, message=reason or "Cancelled")
            notify_appointment(appointment, "cancelled", actor=request.user, note=reason)
        return Response(AppointmentSerializer(appointment, context=self.get_serializer_context()).data)

    @action(detail=False, methods=["get"])
    def calendar(self, request):
        """Appointments between ?start and ?end (max 62 days), with per-day counts. Filters as the list."""
        try:
            start = date.fromisoformat(request.query_params.get("start", ""))
            end = date.fromisoformat(request.query_params.get("end", ""))
        except ValueError:
            raise ValidationError({"start": "Send start and end as YYYY-MM-DD."})
        if end < start or (end - start).days > 62:
            raise ValidationError({"end": "The range must be 0–62 days."})
        qs = self.filter_queryset(self.get_queryset()).filter(date__gte=start, date__lte=end)
        days = {}
        for row in qs.values("date", "status").annotate(n=Count("id")):
            d = days.setdefault(row["date"].isoformat(), {"date": row["date"].isoformat(), "total": 0})
            d[row["status"]] = row["n"]
            d["total"] += row["n"]
        items = [
            {"id": a.id, "date": a.date.isoformat(), "time": a.time.strftime("%H:%M"), "status": a.status, "type": a.type,
             "patient": a.patient_id, "patient_name": a.patient.full_name, "mrn": a.patient.mrn,
             "doctor": a.doctor_id, "doctor_name": a.doctor.full_name,
             "department_name": a.doctor.department.name if a.doctor.department else ""}
            for a in qs.order_by("date", "time")[:1500]
        ]
        return Response({"start": start, "end": end, "days": sorted(days.values(), key=lambda d: d["date"]), "appointments": items})
