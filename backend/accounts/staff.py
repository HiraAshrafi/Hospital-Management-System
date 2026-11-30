"""Staff accounts, roles and the permission catalog (Staff & Role management screens)."""
from django.contrib.auth import password_validation
from django.db import transaction
from django.db.models import Count, Q
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from audit.mixins import AuditedViewSetMixin
from audit.models import AuditLog
from audit.services import log_action

from .models import Permission, Role, StaffProfile, User


# --------------------------------------------------------------------------- serializers
class PermissionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Permission
        fields = ["code", "module", "label"]


class RoleSerializer(serializers.ModelSerializer):
    permissions = serializers.SlugRelatedField(slug_field="code", many=True, queryset=Permission.objects.all())
    user_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Role
        fields = ["id", "code", "name", "description", "is_system", "is_active", "permissions", "user_count",
                  "created_at", "updated_at"]
        read_only_fields = ["is_system", "created_at", "updated_at"]

    def validate_code(self, value):
        if self.instance and self.instance.is_system and value != self.instance.code:
            raise serializers.ValidationError("Built-in role codes can't be changed.")
        return value

    def validate(self, attrs):
        if self.instance and self.instance.code == "super_admin":
            if "permissions" in attrs and set(p.code for p in attrs["permissions"]) != set(
                Permission.objects.values_list("code", flat=True)
            ):
                raise serializers.ValidationError({"permissions": "Super Admin always has every permission."})
            if attrs.get("is_active") is False:
                raise serializers.ValidationError({"is_active": "Super Admin can't be deactivated."})
        return attrs


class StaffProfileSerializer(serializers.ModelSerializer):
    department_name = serializers.CharField(source="department.name", read_only=True, default="")

    class Meta:
        model = StaffProfile
        fields = ["employee_id", "designation", "department", "department_name", "employment_type", "joining_date",
                  "national_id", "address", "emergency_contact_name", "emergency_contact_phone", "notes"]
        read_only_fields = ["employee_id"]


class StaffSerializer(serializers.ModelSerializer):
    role = serializers.SlugRelatedField(slug_field="code", queryset=Role.objects.filter(is_active=True))
    role_name = serializers.CharField(source="role.name", read_only=True, default="")
    profile = StaffProfileSerializer(source="staff_profile", required=False)
    doctor_id = serializers.SerializerMethodField()
    password = serializers.CharField(write_only=True, required=False, min_length=8)

    class Meta:
        model = User
        fields = ["id", "email", "full_name", "phone", "gender", "avatar", "is_active", "is_superuser",
                  "role", "role_name", "profile", "doctor_id", "password", "last_login", "date_joined"]
        read_only_fields = ["avatar", "is_superuser", "last_login", "date_joined"]

    def get_doctor_id(self, obj) -> int | None:
        doctor = getattr(obj, "doctor_profile", None)
        return doctor.pk if doctor else None

    def validate_email(self, value):
        value = value.strip().lower()
        qs = User.objects.filter(email__iexact=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A user with this email already exists.")
        return value

    def validate_password(self, value):
        password_validation.validate_password(value, self.instance)
        return value

    def validate(self, attrs):
        request = self.context["request"]
        role = attrs.get("role")
        if self.instance is None and not attrs.get("password"):
            raise serializers.ValidationError({"password": "Set a password for the new staff account."})
        # Any edit of a Super Admin (password, email, role, active flag...) needs a Super Admin.
        if self.instance is not None and self.instance.is_superuser and not request.user.is_superuser:
            raise serializers.ValidationError({"detail": "Only a Super Admin can change a Super Admin."})
        if role is not None:
            if self.instance is not None and self.instance.pk == request.user.pk and role.pk != self.instance.role_id:
                raise serializers.ValidationError({"role": "You can't change your own role."})
            if role.code == "super_admin" and not request.user.is_superuser:
                raise serializers.ValidationError({"role": "Only a Super Admin can give the Super Admin role."})
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        profile = validated_data.pop("staff_profile", {}) or {}
        password = validated_data.pop("password")
        user = User.objects.create_user(password=password, is_staff=True, **validated_data)
        StaffProfile.objects.create(user=user, **profile)
        return user

    @transaction.atomic
    def update(self, instance, validated_data):
        profile = validated_data.pop("staff_profile", None)
        password = validated_data.pop("password", None)
        for key, value in validated_data.items():
            setattr(instance, key, value)
        if password:
            instance.set_password(password)
        instance.save()
        if profile is not None:
            StaffProfile.objects.update_or_create(user=instance, defaults=profile)
        return instance


# --------------------------------------------------------------------------- views
class PermissionViewSet(viewsets.ReadOnlyModelViewSet):
    """The permission catalog, for the role editor."""

    serializer_class = PermissionSerializer
    queryset = Permission.objects.all()
    pagination_class = None
    lookup_field = "code"
    rbac_perms = {"read": "staff.view"}


class RoleViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    serializer_class = RoleSerializer
    pagination_class = None
    search_fields = ["name", "code"]
    audit_module = "roles"
    rbac_perms = {"read": "staff.view", "create": "roles.manage", "update": "roles.manage", "delete": "roles.manage"}

    def get_queryset(self):
        return Role.objects.prefetch_related("permissions").annotate(
            user_count=Count("users", filter=Q(users__is_active=True), distinct=True)
        ).order_by("-is_system", "name")

    def perform_update(self, serializer):
        before = set(serializer.instance.permissions.values_list("code", flat=True))
        super().perform_update(serializer)
        after = set(serializer.instance.permissions.values_list("code", flat=True))
        if before != after:
            log_action(self.request, AuditLog.Action.UPDATE, serializer.instance, module="roles",
                       changes={"permissions": [sorted(before - after), sorted(after - before)]},
                       message="Permissions changed (removed, added)")

    def destroy(self, request, *args, **kwargs):
        role = self.get_object()
        if role.is_system:
            return Response({"detail": "Built-in roles can't be deleted. Deactivate it instead."},
                            status=status.HTTP_400_BAD_REQUEST)
        if role.users.exists():
            return Response({"detail": "Move the staff in this role to another role first."},
                            status=status.HTTP_400_BAD_REQUEST)
        return super().destroy(request, *args, **kwargs)


class StaffViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    """Staff accounts (admin-panel users) with their role and HR profile."""

    serializer_class = StaffSerializer
    filterset_fields = ["is_active", "role__code", "staff_profile__department"]
    search_fields = ["email", "full_name", "phone", "staff_profile__employee_id", "staff_profile__designation"]
    ordering_fields = ["full_name", "date_joined", "last_login"]
    audit_module = "staff"
    rbac_perms = {"read": "staff.view", "create": "staff.manage", "update": "staff.manage",
                  "delete": "staff.manage", "toggle_active": "staff.manage"}

    def get_queryset(self):
        return (
            User.objects.filter(is_staff=True)
            .select_related("role", "staff_profile", "staff_profile__department", "doctor_profile")
            .order_by("full_name")
        )

    def destroy(self, request, *args, **kwargs):
        user = self.get_object()
        if user == request.user:
            return Response({"detail": "You can't delete your own account."}, status=status.HTTP_400_BAD_REQUEST)
        if user.is_superuser and not request.user.is_superuser:
            return Response({"detail": "Only a Super Admin can delete a Super Admin."}, status=status.HTTP_403_FORBIDDEN)
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"])
    def toggle_active(self, request, pk=None):
        user = self.get_object()
        if user == request.user:
            return Response({"detail": "You can't deactivate your own account."}, status=status.HTTP_400_BAD_REQUEST)
        if user.is_superuser and not request.user.is_superuser:
            return Response({"detail": "Only a Super Admin can deactivate a Super Admin."}, status=status.HTTP_403_FORBIDDEN)
        user.is_active = not user.is_active
        user.save(update_fields=["is_active", "updated_at"])
        log_action(request, AuditLog.Action.STATUS, user, module="staff",
                   changes={"is_active": [not user.is_active, user.is_active]},
                   message="Account activated" if user.is_active else "Account deactivated")
        return Response(self.get_serializer(user).data)
