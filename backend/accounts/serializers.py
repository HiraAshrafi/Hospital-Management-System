from django.contrib.auth import authenticate, password_validation
from rest_framework import serializers
from rest_framework_simplejwt.tokens import RefreshToken

from .models import User


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = [
            "id", "email", "full_name", "phone", "gender", "country", "avatar",
            "is_active", "is_staff", "date_joined", "last_login", "updated_at",
        ]
        read_only_fields = ["id", "date_joined", "last_login", "updated_at"]


class UserCreateSerializer(UserSerializer):
    password = serializers.CharField(write_only=True, min_length=8)

    class Meta(UserSerializer.Meta):
        fields = UserSerializer.Meta.fields + ["password"]

    def validate_password(self, value):
        password_validation.validate_password(value)
        return value

    def create(self, validated_data):
        password = validated_data.pop("password")
        return User.objects.create_user(password=password, **validated_data)


class ProfileSerializer(serializers.ModelSerializer):
    """The logged-in staff member's own profile, role and permission codes (cannot change own flags or role)."""

    role = serializers.SlugRelatedField(slug_field="code", read_only=True)
    role_name = serializers.SerializerMethodField()
    permissions = serializers.SerializerMethodField()
    doctor_id = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "email", "full_name", "phone", "gender", "country", "avatar",
                  "is_staff", "is_superuser", "role", "role_name", "permissions", "doctor_id",
                  "date_joined", "last_login"]
        read_only_fields = ["id", "email", "is_staff", "is_superuser", "date_joined", "last_login"]

    def get_role_name(self, obj) -> str:
        if obj.role_id:
            return obj.role.name
        return "Super Admin" if obj.is_superuser else ""

    def get_permissions(self, obj) -> list[str]:
        from core.permissions import user_permission_codes

        return sorted(user_permission_codes(obj))

    def get_doctor_id(self, obj) -> int | None:
        doctor = getattr(obj, "doctor_profile", None)
        return doctor.pk if doctor else None


class AdminLoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)

    def validate(self, attrs):
        user = authenticate(
            request=self.context.get("request"),
            email=attrs["email"].lower().strip(),
            password=attrs["password"],
        )
        if user is None:
            raise serializers.ValidationError("Invalid email or password.")
        if not user.is_staff:
            raise serializers.ValidationError("You do not have access to the admin panel.")
        refresh = RefreshToken.for_user(user)
        return {
            "access": str(refresh.access_token),
            "refresh": str(refresh),
            "user": ProfileSerializer(user, context=self.context).data,
        }


class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True, min_length=8)

    def validate_current_password(self, value):
        if not self.context["request"].user.check_password(value):
            raise serializers.ValidationError("Current password is incorrect.")
        return value

    def validate_new_password(self, value):
        password_validation.validate_password(value, self.context["request"].user)
        return value
