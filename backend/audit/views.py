import django_filters
from rest_framework import serializers, viewsets

from .models import AuditLog, LoginHistory


class AuditLogSerializer(serializers.ModelSerializer):
    action_label = serializers.CharField(source="get_action_display", read_only=True)
    user_name = serializers.CharField(source="user.full_name", read_only=True, default="")

    class Meta:
        model = AuditLog
        fields = ["id", "user", "user_email", "user_name", "action", "action_label", "module", "model", "object_id",
                  "object_repr", "changes", "message", "ip_address", "user_agent", "created_at"]


class LoginHistorySerializer(serializers.ModelSerializer):
    user_name = serializers.CharField(source="user.full_name", read_only=True, default="")

    class Meta:
        model = LoginHistory
        fields = ["id", "user", "email", "user_name", "channel", "success", "failure_reason", "ip_address",
                  "user_agent", "created_at"]


class AuditLogFilter(django_filters.FilterSet):
    date_from = django_filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    date_to = django_filters.DateFilter(field_name="created_at", lookup_expr="date__lte")

    class Meta:
        model = AuditLog
        fields = ["action", "module", "model", "object_id", "user"]


class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    """Activity log: every change made through the admin panel, plus views of sensitive records."""

    serializer_class = AuditLogSerializer
    filterset_class = AuditLogFilter
    search_fields = ["user_email", "object_repr", "message", "model"]
    ordering_fields = ["created_at"]
    rbac_perms = {"read": "audit.view"}

    def get_queryset(self):
        return AuditLog.objects.select_related("user")


class LoginHistoryFilter(django_filters.FilterSet):
    date_from = django_filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    date_to = django_filters.DateFilter(field_name="created_at", lookup_expr="date__lte")

    class Meta:
        model = LoginHistory
        fields = ["success", "channel", "user"]


class LoginHistoryViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = LoginHistorySerializer
    filterset_class = LoginHistoryFilter
    search_fields = ["email", "ip_address"]
    ordering_fields = ["created_at"]
    rbac_perms = {"read": "audit.view"}

    def get_queryset(self):
        return LoginHistory.objects.select_related("user")
