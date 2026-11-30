"""
Tenants (customer hospitals), their branches, and what each hospital has licensed.

Every hospital-owned table carries a non-null `tenant` (see core.tenancy.TenantOwnedModel); one hospital can never read
or write another hospital's rows (API scoping + PostgreSQL row-level security).
"""
from decimal import Decimal

from django.conf import settings as django_settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class Tenant(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        SUSPENDED = "suspended", "Suspended"
        CANCELLED = "cancelled", "Cancelled"

    name = models.CharField(max_length=150)
    slug = models.SlugField(max_length=60, unique=True)
    legal_name = models.CharField(max_length=200, blank=True)
    registration_no = models.CharField("licence / registration no.", max_length=60, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    website = models.URLField(blank=True)
    address = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    country = models.CharField(max_length=100, default="Bangladesh")
    timezone = models.CharField(max_length=50, default="Asia/Dhaka")
    currency = models.CharField(max_length=3, default="BDT")
    logo = models.ImageField(upload_to="tenant-logos/", blank=True, null=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    settings = models.JSONField(default=dict, blank=True, help_text="Hospital-specific settings")
    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def is_active(self) -> bool:
        return self.status == self.Status.ACTIVE


class Branch(models.Model):
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="branches")
    name = models.CharField(max_length=150)
    code = models.CharField(max_length=20)
    address = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    is_main = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_main", "name"]
        verbose_name_plural = "branches"
        constraints = [
            models.UniqueConstraint(fields=["tenant", "code"], name="unique_branch_code_per_tenant"),
            models.UniqueConstraint(fields=["tenant"], condition=Q(is_main=True), name="one_main_branch_per_tenant"),
        ]

    def __str__(self):
        return f"{self.tenant.name} · {self.name}"


class Module(models.Model):
    """A sellable feature module. Core modules are always on; the rest come with a subscription."""

    code = models.SlugField(max_length=40, unique=True)
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=255, blank=True)
    category = models.CharField(max_length=30, default="clinical")
    is_core = models.BooleanField(default=False)
    price_monthly = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    price_yearly = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "name"]

    def __str__(self):
        return self.name


class SubscriptionPlan(models.Model):
    code = models.SlugField(max_length=40, unique=True)
    name = models.CharField(max_length=60)
    description = models.CharField(max_length=255, blank=True)
    price_monthly = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    price_yearly = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    modules = models.ManyToManyField(Module, blank=True, related_name="plans")
    max_users = models.PositiveIntegerField(null=True, blank=True, help_text="Empty = unlimited")
    max_branches = models.PositiveIntegerField(null=True, blank=True, help_text="Empty = unlimited")
    ai_tokens_monthly = models.PositiveIntegerField(default=0, help_text="AI tokens per month (0 = no AI)")
    is_public = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "price_monthly"]

    def __str__(self):
        return self.name


class Subscription(models.Model):
    class Cycle(models.TextChoices):
        MONTHLY = "monthly", "Monthly"
        YEARLY = "yearly", "Yearly"

    class Status(models.TextChoices):
        TRIAL = "trial", "Trial"
        ACTIVE = "active", "Active"
        PAST_DUE = "past_due", "Payment due"
        EXPIRED = "expired", "Expired"
        CANCELLED = "cancelled", "Cancelled"

    LIVE = (Status.TRIAL, Status.ACTIVE, Status.PAST_DUE)

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="subscriptions")
    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.PROTECT, related_name="subscriptions")
    cycle = models.CharField(max_length=10, choices=Cycle.choices, default=Cycle.MONTHLY)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    starts_on = models.DateField(default=timezone.localdate)
    ends_on = models.DateField(help_text="End of the current paid period")
    auto_renew = models.BooleanField(default=True)
    price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"), help_text="Agreed price per cycle")
    # The modules this hospital may use. Starts as the plan's modules; the platform can switch modules on or off.
    modules = models.ManyToManyField(Module, blank=True, related_name="subscriptions")
    max_users = models.PositiveIntegerField(null=True, blank=True, help_text="Override the plan limit")
    max_branches = models.PositiveIntegerField(null=True, blank=True, help_text="Override the plan limit")
    ai_tokens_monthly = models.PositiveIntegerField(null=True, blank=True, help_text="Override the plan limit")
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-starts_on"]
        constraints = [
            # One live subscription per hospital at a time.
            models.UniqueConstraint(fields=["tenant"], condition=Q(status__in=["trial", "active", "past_due"]),
                                    name="one_live_subscription_per_tenant"),
            models.CheckConstraint(condition=Q(ends_on__gte=models.F("starts_on")), name="subscription_end_after_start"),
        ]

    def __str__(self):
        return f"{self.tenant} · {self.plan} ({self.get_status_display()})"

    @property
    def is_current(self) -> bool:
        return self.status in self.LIVE and self.ends_on >= timezone.localdate()

    def limit(self, name):
        own = getattr(self, name)
        return own if own is not None else getattr(self.plan, name)


class SubscriptionInvoice(models.Model):
    """What the platform bills a hospital for its subscription."""

    class Status(models.TextChoices):
        DUE = "due", "Due"
        PAID = "paid", "Paid"
        VOID = "void", "Void"

    number = models.CharField(max_length=20, unique=True, null=True, blank=True, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="subscription_invoices")
    subscription = models.ForeignKey(Subscription, on_delete=models.PROTECT, related_name="invoices")
    period_start = models.DateField()
    period_end = models.DateField()
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DUE, db_index=True)
    due_date = models.DateField()
    paid_at = models.DateTimeField(null=True, blank=True)
    payment_method = models.CharField(max_length=30, blank=True)
    payment_reference = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-period_start"]
        constraints = [models.CheckConstraint(condition=Q(amount__gte=0), name="subscription_invoice_amount_not_negative")]

    def __str__(self):
        return self.number or f"Draft #{self.pk}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.number:
            self.number = f"SUB{self.created_at:%y}{self.pk:05d}"
            super().save(update_fields=["number"])
