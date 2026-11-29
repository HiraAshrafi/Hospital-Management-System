import django_filters
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from audit.mixins import AuditedViewSetMixin

from .models import Hospital, HospitalRequest
from .serializers import HospitalRequestSerializer, HospitalSerializer, RequestReviewSerializer


class HospitalFilter(django_filters.FilterSet):
    class Meta:
        model = Hospital
        fields = ["is_active", "country", "city", "hospital_type", "emergency_available"]


class HospitalViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    """Admin management of hospitals and their directory visibility."""
    rbac_perms = {"read": "hospitals.view", "*": "hospitals.manage"}
    audit_module = "hospitals"

    serializer_class = HospitalSerializer
    filterset_class = HospitalFilter
    search_fields = ["name", "street", "city", "state", "country", "phone", "email", "hospital_type"]
    ordering_fields = ["name", "city", "country", "created_at", "manager_assigned_at", "pending_requests", "bed_capacity"]

    def get_queryset(self):
        return (
            Hospital.objects.select_related("manager", "created_by")
            .annotate(pending_requests=Count("requests", filter=Q(requests__status=HospitalRequest.Status.PENDING)))
            .order_by("-created_at")
        )

    def _save_create(self, serializer):
        serializer.save(created_by=self.request.user)

    @action(detail=True, methods=["post"])
    def remove_manager(self, request, pk=None):
        hospital = self.get_object()
        hospital.manager = None
        hospital.manager_assigned_at = None
        hospital.save(update_fields=["manager", "manager_assigned_at", "updated_at"])
        return Response(self.get_serializer(self.get_queryset().get(pk=hospital.pk)).data)


class HospitalRequestViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """Review queue for hospital manager and new-hospital submissions."""

    rbac_perms = {"read": "hospitals.view", "*": "hospitals.manage"}

    serializer_class = HospitalRequestSerializer
    queryset = HospitalRequest.objects.select_related("hospital", "user", "reviewed_by")
    filterset_fields = ["status", "type", "hospital"]
    search_fields = ["hospital__name", "hospital__city", "first_name", "last_name", "user__email"]
    ordering_fields = ["created_at", "reviewed_at"]

    def _review_note(self, request):
        serializer = RequestReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data.get("note", "")

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        note = self._review_note(request)
        with transaction.atomic():
            hospital_request = HospitalRequest.objects.select_for_update().get(pk=self.get_object().pk)
            hospital = Hospital.objects.select_for_update().get(pk=hospital_request.hospital_id)

            if hospital_request.status != HospitalRequest.Status.PENDING:
                return Response(
                    {"detail": f"This request is already {hospital_request.status}."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if hospital_request.user is None:
                return Response(
                    {"detail": "The account that made this request no longer exists."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if hospital.manager_id and hospital.manager_id != hospital_request.user_id:
                return Response(
                    {"detail": f"This hospital is already managed by {hospital.manager.email}. "
                               "Remove that manager before approving another request."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            now = timezone.now()
            hospital_request.status = HospitalRequest.Status.APPROVED
            hospital_request.admin_note = note
            hospital_request.reviewed_by = request.user
            hospital_request.reviewed_at = now
            hospital_request.save()

            hospital.manager = hospital_request.user
            hospital.manager_assigned_at = now
            if hospital_request.type == HospitalRequest.Type.NEW_HOSPITAL:
                hospital.is_active = True
            hospital.save()

            hospital.requests.filter(status=HospitalRequest.Status.PENDING).exclude(
                pk=hospital_request.pk
            ).update(
                status=HospitalRequest.Status.REJECTED,
                admin_note="Another management request for this hospital was approved.",
                reviewed_by=request.user,
                reviewed_at=now,
                updated_at=now,
            )

        return Response(self.get_serializer(self.get_queryset().get(pk=hospital_request.pk)).data)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        note = self._review_note(request)
        hospital_request = self.get_object()
        if hospital_request.status != HospitalRequest.Status.PENDING:
            return Response(
                {"detail": f"This request is already {hospital_request.status}."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        hospital_request.status = HospitalRequest.Status.REJECTED
        hospital_request.admin_note = note
        hospital_request.reviewed_by = request.user
        hospital_request.reviewed_at = timezone.now()
        hospital_request.save()
        return Response(self.get_serializer(hospital_request).data)
