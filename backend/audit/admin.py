from django.contrib import admin

from .models import AuditLog, LoginHistory


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ["created_at", "user_email", "action", "module", "model", "object_repr"]
    list_filter = ["action", "module"]
    search_fields = ["user_email", "object_repr", "object_id"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(LoginHistory)
class LoginHistoryAdmin(admin.ModelAdmin):
    list_display = ["created_at", "email", "channel", "success", "ip_address"]
    list_filter = ["success", "channel"]
    search_fields = ["email", "ip_address"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
