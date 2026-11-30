from django.contrib.auth import password_validation
from rest_framework import serializers

from .models import Branch, Module, Subscription, SubscriptionInvoice, SubscriptionPlan, Tenant


class ModuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Module
        fields = ["id", "code", "name", "description", "category", "is_core", "price_monthly", "price_yearly", "sort_order"]
        read_only_fields = ["code", "is_core"]


class PlanSerializer(serializers.ModelSerializer):
    modules = serializers.SlugRelatedField(slug_field="code", many=True, queryset=Module.objects.all())
    subscriber_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = SubscriptionPlan
        fields = ["id", "code", "name", "description", "price_monthly", "price_yearly", "modules", "max_users", "max_branches",
                  "ai_tokens_monthly", "is_public", "is_active", "sort_order", "subscriber_count"]


class SubscriptionSerializer(serializers.ModelSerializer):
    plan_code = serializers.CharField(source="plan.code", read_only=True)
    plan_name = serializers.CharField(source="plan.name", read_only=True)
    modules = serializers.SlugRelatedField(slug_field="code", many=True, read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    is_current = serializers.BooleanField(read_only=True)
    max_users_effective = serializers.SerializerMethodField()
    max_branches_effective = serializers.SerializerMethodField()
    ai_tokens_effective = serializers.SerializerMethodField()

    class Meta:
        model = Subscription
        fields = ["id", "tenant", "plan", "plan_code", "plan_name", "cycle", "status", "status_label", "starts_on", "ends_on",
                  "auto_renew", "price", "modules", "max_users", "max_branches", "ai_tokens_monthly", "max_users_effective",
                  "max_branches_effective", "ai_tokens_effective", "is_current", "notes", "created_at"]
        read_only_fields = fields

    def get_max_users_effective(self, obj) -> int | None:
        return obj.limit("max_users")

    def get_max_branches_effective(self, obj) -> int | None:
        return obj.limit("max_branches")

    def get_ai_tokens_effective(self, obj) -> int | None:
        return obj.limit("ai_tokens_monthly")


class SubscriptionInvoiceSerializer(serializers.ModelSerializer):
    tenant_name = serializers.CharField(source="tenant.name", read_only=True)
    plan_name = serializers.CharField(source="subscription.plan.name", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = SubscriptionInvoice
        fields = ["id", "number", "tenant", "tenant_name", "subscription", "plan_name", "period_start", "period_end", "amount",
                  "status", "status_label", "due_date", "paid_at", "payment_method", "payment_reference", "created_at"]
        read_only_fields = fields


class BranchSerializer(serializers.ModelSerializer):
    staff_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Branch
        fields = ["id", "tenant", "name", "code", "address", "city", "phone", "email", "latitude", "longitude", "is_main",
                  "is_active", "staff_count", "created_at", "updated_at"]
        read_only_fields = ["tenant", "is_main", "created_at", "updated_at"]

    def validate_code(self, value):
        value = value.strip().upper()
        tenant = self.context["tenant"]
        qs = Branch.objects.filter(tenant=tenant, code=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("Another branch already uses this code.")
        return value

    def validate_is_active(self, value):
        if self.instance and self.instance.is_main and not value:
            raise serializers.ValidationError("The main branch can't be closed.")
        return value


class TenantSerializer(serializers.ModelSerializer):
    """A hospital as the platform sees it (with counts and its current subscription)."""

    subscription = serializers.SerializerMethodField()
    branch_count = serializers.IntegerField(read_only=True, default=0)
    staff_count = serializers.IntegerField(read_only=True, default=0)
    patient_count = serializers.IntegerField(read_only=True, default=0)
    doctor_count = serializers.IntegerField(read_only=True, default=0)
    status_label = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = Tenant
        fields = ["id", "name", "slug", "legal_name", "registration_no", "email", "phone", "website", "address", "city", "country",
                  "timezone", "currency", "logo", "status", "status_label", "settings", "branch_count", "staff_count",
                  "patient_count", "doctor_count", "subscription", "created_at", "updated_at"]
        read_only_fields = ["slug", "status", "created_at", "updated_at"]

    def get_subscription(self, obj) -> dict | None:
        sub = next((s for s in obj.subscriptions.all() if s.status in Subscription.LIVE), None) \
            if hasattr(obj, "_prefetched_objects_cache") and "subscriptions" in obj._prefetched_objects_cache \
            else obj.subscriptions.filter(status__in=Subscription.LIVE).select_related("plan").first()
        return SubscriptionSerializer(sub).data if sub else None


class HospitalProfileSerializer(serializers.ModelSerializer):
    """What a hospital can edit about itself."""

    class Meta:
        model = Tenant
        fields = ["id", "name", "slug", "legal_name", "registration_no", "email", "phone", "website", "address", "city", "country",
                  "timezone", "currency", "logo", "status", "settings"]
        read_only_fields = ["slug", "status"]


class TenantCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=150)
    legal_name = serializers.CharField(max_length=200, required=False, allow_blank=True)
    registration_no = serializers.CharField(max_length=60, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    address = serializers.CharField(max_length=255, required=False, allow_blank=True)
    city = serializers.CharField(max_length=100, required=False, allow_blank=True)
    country = serializers.CharField(max_length=100, required=False, default="Bangladesh")
    plan = serializers.SlugRelatedField(slug_field="code", queryset=SubscriptionPlan.objects.filter(is_active=True))
    cycle = serializers.ChoiceField(choices=Subscription.Cycle.choices, default=Subscription.Cycle.MONTHLY)
    trial_days = serializers.IntegerField(min_value=0, max_value=90, default=0)
    # Optional first Hospital Admin account.
    admin_email = serializers.EmailField(required=False, allow_blank=True)
    admin_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    admin_password = serializers.CharField(write_only=True, required=False, allow_blank=True, min_length=8)

    def validate(self, attrs):
        if attrs.get("admin_email"):
            from accounts.models import User

            if User.objects.filter(email__iexact=attrs["admin_email"]).exists():
                raise serializers.ValidationError({"admin_email": "A user with this email already exists."})
            if not attrs.get("admin_password"):
                raise serializers.ValidationError({"admin_password": "Set a password for the hospital admin."})
            password_validation.validate_password(attrs["admin_password"])
        return attrs


class AssignAdminSerializer(serializers.Serializer):
    email = serializers.EmailField()
    full_name = serializers.CharField(max_length=150)
    password = serializers.CharField(min_length=8, write_only=True)

    def validate_password(self, value):
        password_validation.validate_password(value)
        return value


class ChangeSubscriptionSerializer(serializers.Serializer):
    plan = serializers.SlugRelatedField(slug_field="code", queryset=SubscriptionPlan.objects.filter(is_active=True))
    cycle = serializers.ChoiceField(choices=Subscription.Cycle.choices, default=Subscription.Cycle.MONTHLY)
    price = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, min_value=0)
    status = serializers.ChoiceField(choices=[("active", "Active"), ("trial", "Trial")], default="active")


class SubscriptionSettingsSerializer(serializers.Serializer):
    modules = serializers.SlugRelatedField(slug_field="code", many=True, queryset=Module.objects.all(), required=False)
    auto_renew = serializers.BooleanField(required=False)
    ends_on = serializers.DateField(required=False)
    max_users = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    max_branches = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    ai_tokens_monthly = serializers.IntegerField(min_value=0, required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True)
