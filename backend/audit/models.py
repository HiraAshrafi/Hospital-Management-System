from django.conf import settings
from django.db import models


class AuditLog(models.Model):
    """Who did what to which record, when and from where. Rows are append-only."""

    class Action(models.TextChoices):
        CREATE = "create", "Created"
        UPDATE = "update", "Updated"
        DELETE = "delete", "Deleted"
        RESTORE = "restore", "Restored"
        VIEW = "view", "Viewed sensitive record"
        DOWNLOAD = "download", "Downloaded file"
        EXPORT = "export", "Exported report"
        STATUS = "status", "Changed status"
        PAYMENT = "payment", "Payment"
        OTHER = "other", "Other"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="audit_logs",
    )
    user_email = models.EmailField(blank=True, help_text="Kept even if the user is later deleted")
    tenant = models.ForeignKey("tenancy.Tenant", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                               help_text="Hospital the action happened in (empty = platform)")
    action = models.CharField(max_length=20, choices=Action.choices)
    module = models.CharField(max_length=40, blank=True, help_text="e.g. patients, billing")
    model = models.CharField(max_length=80, blank=True, help_text="app_label.model")
    object_id = models.CharField(max_length=64, blank=True)
    object_repr = models.CharField(max_length=255, blank=True)
    changes = models.JSONField(default=dict, blank=True, help_text='{"field": [old, new]}')
    message = models.CharField(max_length=255, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["model", "object_id"]),
            models.Index(fields=["user", "-created_at"]),
            models.Index(fields=["module", "-created_at"]),
        ]

    def __str__(self):
        return f"{self.user_email or 'system'} {self.action} {self.model}#{self.object_id}"


class LoginHistory(models.Model):
    class Channel(models.TextChoices):
        ADMIN = "admin", "Admin panel"
        APP = "app", "Mobile app"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="login_history",
    )
    email = models.EmailField()
    tenant = models.ForeignKey("tenancy.Tenant", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    channel = models.CharField(max_length=10, choices=Channel.choices, default=Channel.ADMIN)
    success = models.BooleanField()
    failure_reason = models.CharField(max_length=120, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "login history"
        indexes = [models.Index(fields=["email", "-created_at"]), models.Index(fields=["success", "-created_at"])]

    def __str__(self):
        return f"{self.email} {'ok' if self.success else 'failed'} {self.created_at:%Y-%m-%d %H:%M}"
