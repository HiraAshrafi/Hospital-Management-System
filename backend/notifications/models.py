from django.conf import settings
from django.db import models


class Notification(models.Model):
    """An in-app notification for one staff member (bell icon)."""

    class Category(models.TextChoices):
        APPOINTMENT = "appointment", "Appointment"
        ADMISSION = "admission", "Admission"
        LAB = "lab", "Laboratory"
        PHARMACY = "pharmacy", "Pharmacy"
        BILLING = "billing", "Billing"
        SYSTEM = "system", "System"

    class Level(models.TextChoices):
        INFO = "info", "Info"
        SUCCESS = "success", "Success"
        WARNING = "warning", "Warning"
        DANGER = "danger", "Urgent"

    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.SYSTEM)
    level = models.CharField(max_length=10, choices=Level.choices, default=Level.INFO)
    title = models.CharField(max_length=150)
    body = models.CharField(max_length=500, blank=True)
    link = models.CharField(max_length=255, blank=True, help_text="Admin panel path to open, e.g. /appointments")
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["recipient", "read_at", "-created_at"])]

    def __str__(self):
        return f"{self.recipient}: {self.title}"
