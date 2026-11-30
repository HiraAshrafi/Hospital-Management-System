from django.contrib.auth.models import update_last_login
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from audit.mixins import AuditedViewSetMixin
from audit.models import AuditLog
from audit.services import log_action, record_login

from .models import User
from .serializers import (
    AdminLoginSerializer, ChangePasswordSerializer, ProfileSerializer,
    UserCreateSerializer, UserSerializer,
)


@extend_schema(tags=["auth"], summary="Admin login (staff only)", request=AdminLoginSerializer, responses=OpenApiTypes.OBJECT)
class AdminLoginView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = "auth"

    def post(self, request):
        serializer = AdminLoginSerializer(data=request.data, context={"request": request})
        email = str(request.data.get("email", "")).strip().lower()
        try:
            serializer.is_valid(raise_exception=True)
        except ValidationError as exc:
            reason = "; ".join(str(m) for m in exc.detail.get("non_field_errors", [])) if isinstance(exc.detail, dict) else ""
            record_login(request, email, user=User.objects.filter(email__iexact=email).first(), success=False,
                         reason=reason or "Invalid input")
            raise
        user = User.objects.get(pk=serializer.validated_data["user"]["id"])
        update_last_login(None, user)
        record_login(request, user.email, user=user, success=True)
        return Response(serializer.validated_data)


@extend_schema(tags=["auth"], summary="Admin logout", request=inline_serializer("AdminLogout", {"refresh": serializers.CharField()}), responses={205: None})
class LogoutView(APIView):
    rbac_perms = {"*": "staff"}

    def post(self, request):
        try:
            RefreshToken(request.data.get("refresh", "")).blacklist()
        except TokenError:
            pass
        return Response(status=status.HTTP_205_RESET_CONTENT)


@extend_schema(tags=["auth"], request=ProfileSerializer, responses=ProfileSerializer)
class MeView(APIView):
    rbac_perms = {"*": "staff"}

    def get(self, request):
        return Response(ProfileSerializer(request.user, context={"request": request}).data)

    def patch(self, request):
        serializer = ProfileSerializer(request.user, data=request.data, partial=True,
                                       context={"request": request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


@extend_schema(tags=["auth"], summary="Change own admin password", request=ChangePasswordSerializer, responses=OpenApiTypes.OBJECT)
class ChangePasswordView(APIView):
    rbac_perms = {"*": "staff"}

    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        request.user.set_password(serializer.validated_data["new_password"])
        request.user.save(update_fields=["password"])
        return Response({"detail": "Password updated."})


class UserViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    """Admin management of app users: list/search/filter, create, edit, block, delete."""

    queryset = User.objects.all()
    audit_module = "users"
    rbac_perms = {"read": "staff.view", "create": "staff.manage", "update": "staff.manage",
                  "delete": "staff.manage", "toggle_active": "staff.manage"}
    filterset_fields = ["is_active", "is_staff", "gender", "country"]
    search_fields = ["email", "full_name", "phone"]
    ordering_fields = ["date_joined", "last_login", "full_name", "email"]

    def get_serializer_class(self):
        return UserCreateSerializer if self.action == "create" else UserSerializer

    def _save_update(self, serializer):
        # An admin may not demote or block themselves by accident; superusers are managed by superusers only.
        if serializer.instance == self.request.user:
            serializer.validated_data.pop("is_staff", None)
            serializer.validated_data.pop("is_active", None)
        if serializer.instance.is_superuser and not self.request.user.is_superuser:
            raise PermissionDenied("Only a Super Admin can edit a Super Admin.")
        serializer.save()

    def destroy(self, request, *args, **kwargs):
        user = self.get_object()
        if user == request.user:
            return Response({"detail": "You cannot delete your own account."},
                            status=status.HTTP_400_BAD_REQUEST)
        if user.is_superuser and not request.user.is_superuser:
            raise PermissionDenied("Only a Super Admin can delete a Super Admin.")
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"])
    def toggle_active(self, request, pk=None):
        user = self.get_object()
        if user == request.user:
            return Response({"detail": "You cannot block your own account."},
                            status=status.HTTP_400_BAD_REQUEST)
        if user.is_superuser and not request.user.is_superuser:
            raise PermissionDenied("Only a Super Admin can block a Super Admin.")
        user.is_active = not user.is_active
        user.save(update_fields=["is_active", "updated_at"])
        log_action(request, AuditLog.Action.STATUS, user, module="users",
                   changes={"is_active": [not user.is_active, user.is_active]})
        return Response(UserSerializer(user, context={"request": request}).data)
