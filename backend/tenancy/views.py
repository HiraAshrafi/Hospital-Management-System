"""Platform (Super Admin) management of hospitals and subscriptions, plus each hospital's own profile and branches."""
from datetime import timedelta

from django.db import connection, transaction
from django.db.models import Count, DecimalField, IntegerField, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce, TruncMonth
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.models import AuditLog
from audit.services import log_action
from core.tenancy import TenantViewSetMixin, enabled_modules

from . import services
from .models import Branch, Module, Subscription, SubscriptionInvoice, SubscriptionPlan, Tenant
from .serializers import (
    AssignAdminSerializer, BranchSerializer, ChangeSubscriptionSerializer, HospitalProfileSerializer, ModuleSerializer,
    PlanSerializer, SubscriptionInvoiceSerializer, SubscriptionSerializer, SubscriptionSettingsSerializer,
    TenantCreateSerializer, TenantSerializer,
)

ZERO = Value(0, output_field=DecimalField(max_digits=14, decimal_places=2))


def _count(model, **filters):
    qs = model.objects.filter(tenant=OuterRef("pk"), **filters).order_by().values("tenant").annotate(c=Count("pk")).values("c")
    return Coalesce(Subquery(qs, output_field=IntegerField()), 0)


# ============================================================================ platform: hospitals
class TenantViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, mixins.UpdateModelMixin,
                    viewsets.GenericViewSet):
    """Super Admin: every hospital on the platform."""

    platform_only = True
    rbac_perms = {"*": "staff"}
    serializer_class = TenantSerializer
    filterset_fields = ["status", "city", "country"]
    search_fields = ["name", "slug", "legal_name", "email", "phone", "city", "registration_no"]
    ordering_fields = ["name", "created_at"]

    def get_queryset(self):
        from hms.models import Doctor, Patient

        return Tenant.objects.prefetch_related("subscriptions__plan", "subscriptions__modules").annotate(
            branch_count=Count("branches", distinct=True),
            staff_count=Count("users", filter=Q(users__is_staff=True, users__is_active=True), distinct=True),
            patient_count=_count(Patient, deleted_at__isnull=True),
            doctor_count=_count(Doctor, deleted_at__isnull=True),
        ).order_by("name")

    def create(self, request, *args, **kwargs):
        from accounts.models import Role, StaffProfile, User

        body = TenantCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = dict(body.validated_data)
        admin = {k: d.pop(k, "") for k in ("admin_email", "admin_name", "admin_password")}
        with transaction.atomic():
            tenant = services.create_hospital(created_by=request.user, **d)
            if admin["admin_email"]:
                user = User.objects.create_user(email=admin["admin_email"].lower(), password=admin["admin_password"],
                                                full_name=admin["admin_name"], is_staff=True, tenant=tenant,
                                                role=Role.objects.get(code="hospital_admin", tenant__isnull=True))
                StaffProfile.objects.create(user=user, designation="Hospital Admin", branch=tenant.branches.first())
            log_action(request, AuditLog.Action.CREATE, tenant, module="platform",
                       message=f"Registered on {d['plan'].name} ({d['cycle']})")
        return Response(self.get_serializer(self.get_queryset().get(pk=tenant.pk)).data, status=status.HTTP_201_CREATED)

    def perform_update(self, serializer):
        before = {f: getattr(serializer.instance, f) for f in ("name", "email", "phone", "city")}
        serializer.save()
        changes = {k: [v, getattr(serializer.instance, k)] for k, v in before.items() if v != getattr(serializer.instance, k)}
        log_action(self.request, AuditLog.Action.UPDATE, serializer.instance, module="platform", changes=changes)

    def _set_status(self, request, new_status, message):
        tenant = self.get_object()
        old = tenant.status
        tenant.status = new_status
        tenant.save(update_fields=["status", "updated_at"])
        log_action(request, AuditLog.Action.STATUS, tenant, module="platform", changes={"status": [old, new_status]}, message=message)
        return Response(self.get_serializer(self.get_queryset().get(pk=tenant.pk)).data)

    @action(detail=True, methods=["post"])
    def activate(self, request, pk=None):
        return self._set_status(request, Tenant.Status.ACTIVE, "Hospital activated")

    @action(detail=True, methods=["post"])
    def suspend(self, request, pk=None):
        return self._set_status(request, Tenant.Status.SUSPENDED, str(request.data.get("reason", "Suspended"))[:200])

    @action(detail=True, methods=["post"])
    def assign_admin(self, request, pk=None):
        from accounts.models import Role, StaffProfile, User

        tenant = self.get_object()
        body = AssignAdminSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        if User.objects.filter(email__iexact=d["email"]).exists():
            raise ValidationError({"email": "A user with this email already exists."})
        user = User.objects.create_user(email=d["email"].lower(), password=d["password"], full_name=d["full_name"], is_staff=True,
                                        tenant=tenant, role=Role.objects.get(code="hospital_admin", tenant__isnull=True))
        StaffProfile.objects.create(user=user, designation="Hospital Admin", branch=tenant.branches.filter(is_main=True).first())
        log_action(request, AuditLog.Action.CREATE, user, module="platform", message=f"Hospital admin for {tenant.name}")
        return Response({"id": user.pk, "email": user.email}, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def change_subscription(self, request, pk=None):
        tenant = self.get_object()
        body = ChangeSubscriptionSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        sub = services.start_subscription(tenant, d["plan"], cycle=d["cycle"], status=d["status"], price=d.get("price"))
        log_action(request, AuditLog.Action.UPDATE, tenant, module="platform", message=f"Subscription: {sub.plan.name} ({sub.cycle})")
        return Response(SubscriptionSerializer(sub).data)

    @action(detail=True, methods=["post"])
    def subscription_settings(self, request, pk=None):
        """Switch modules on/off, change limits, end date or auto-renew of the current subscription."""
        tenant = self.get_object()
        sub = Subscription.objects.filter(tenant=tenant, status__in=Subscription.LIVE).first()
        if sub is None:
            raise ValidationError({"detail": "This hospital has no live subscription. Start one first."})
        body = SubscriptionSettingsSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = dict(body.validated_data)
        modules = d.pop("modules", None)
        with transaction.atomic():
            for key, value in d.items():
                setattr(sub, key, value)
            sub.save()
            if modules is not None:
                before = set(sub.modules.values_list("code", flat=True))
                sub.modules.set(modules)
                after = {m.code for m in modules}
                log_action(request, AuditLog.Action.UPDATE, tenant, module="platform", message="Modules changed (removed, added)",
                           changes={"modules": [sorted(before - after), sorted(after - before)]})
        return Response(SubscriptionSerializer(sub).data)

    @action(detail=True, methods=["get"])
    def activity(self, request, pk=None):
        from audit.views import AuditLogSerializer

        logs = AuditLog.objects.filter(tenant_id=pk).select_related("user")[:30]
        return Response(AuditLogSerializer(logs, many=True).data)


class PlanViewSet(viewsets.ModelViewSet):
    platform_only = True
    rbac_perms = {"*": "staff"}
    serializer_class = PlanSerializer
    pagination_class = None

    def get_queryset(self):
        return SubscriptionPlan.objects.prefetch_related("modules").annotate(
            subscriber_count=Count("subscriptions", filter=Q(subscriptions__status__in=Subscription.LIVE), distinct=True))

    def destroy(self, request, *args, **kwargs):
        plan = self.get_object()
        if plan.subscriptions.exists():
            return Response({"detail": "This plan has subscriptions. Mark it inactive instead."}, status=status.HTTP_400_BAD_REQUEST)
        return super().destroy(request, *args, **kwargs)


class ModuleViewSet(mixins.ListModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    platform_only = True
    rbac_perms = {"*": "staff"}
    serializer_class = ModuleSerializer
    queryset = Module.objects.all()
    pagination_class = None


class SubscriptionInvoiceViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    platform_only = True
    rbac_perms = {"*": "staff"}
    serializer_class = SubscriptionInvoiceSerializer
    filterset_fields = ["tenant", "status"]
    search_fields = ["number", "tenant__name"]

    def get_queryset(self):
        return SubscriptionInvoice.objects.select_related("tenant", "subscription__plan")

    @action(detail=True, methods=["post"])
    def mark_paid(self, request, pk=None):
        invoice = self.get_object()
        if invoice.status != SubscriptionInvoice.Status.DUE:
            raise ValidationError({"detail": "Only due invoices can be marked paid."})
        invoice.status = SubscriptionInvoice.Status.PAID
        invoice.paid_at = timezone.now()
        invoice.payment_method = str(request.data.get("payment_method", ""))[:30]
        invoice.payment_reference = str(request.data.get("payment_reference", ""))[:100]
        invoice.save()
        Subscription.objects.filter(pk=invoice.subscription_id, status=Subscription.Status.PAST_DUE).update(status=Subscription.Status.ACTIVE)
        log_action(request, AuditLog.Action.PAYMENT, invoice, module="platform", message=f"Subscription invoice paid: {invoice.amount}")
        return Response(self.get_serializer(invoice).data)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        invoice = self.get_object()
        if invoice.status != SubscriptionInvoice.Status.DUE:
            raise ValidationError({"detail": "Only due invoices can be voided."})
        invoice.status = SubscriptionInvoice.Status.VOID
        invoice.save(update_fields=["status"])
        return Response(self.get_serializer(invoice).data)


class PlatformDashboardView(APIView):
    """Super Admin overview across every hospital."""

    platform_only = True
    rbac_perms = {"*": "staff"}

    def get(self, request):
        from accounts.models import User
        from audit.views import AuditLogSerializer
        from billing.models import Payment
        from hms.models import Appointment, Doctor, Patient

        today = timezone.localdate()
        year_ago = (today.replace(day=1) - timedelta(days=330)).replace(day=1)
        tenants = Tenant.objects.all()
        live = Subscription.objects.filter(status__in=Subscription.LIVE)

        def monthly(qs, date_field, value=None):
            rows = qs.filter(**{f"{date_field}__date__gte": year_ago}).annotate(m=TruncMonth(date_field)).values("m")
            rows = rows.annotate(v=Coalesce(Sum(value), ZERO) if value else Count("pk")).order_by("m")
            return {r["m"].strftime("%Y-%m"): float(r["v"]) for r in rows}

        months = []
        cursor = year_ago
        while cursor <= today:
            months.append(cursor.strftime("%Y-%m"))
            cursor = (cursor + timedelta(days=32)).replace(day=1)
        signups = monthly(tenants, "created_at")
        revenue = monthly(Payment.objects.filter(status="completed"), "paid_at", "amount")
        sub_revenue = monthly(SubscriptionInvoice.objects.filter(status="paid"), "paid_at", "amount")

        module_usage = [{"code": m.code, "name": m.name, "hospitals": live.filter(modules=m).count()}
                        for m in Module.objects.filter(is_core=False)]
        started = timezone.now()
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
        db_ms = round((timezone.now() - started).total_seconds() * 1000, 1)

        return Response({
            "hospitals": tenants.count(),
            "active_hospitals": tenants.filter(status=Tenant.Status.ACTIVE).count(),
            "inactive_hospitals": tenants.exclude(status=Tenant.Status.ACTIVE).count(),
            "branches": Branch.objects.filter(is_active=True).count(),
            "doctors": Doctor.objects.count(),
            "patients": Patient.objects.count(),
            "staff": User.objects.filter(is_staff=True, is_active=True, tenant__isnull=False).count(),
            "appointments": Appointment.objects.count(),
            "revenue_total": Payment.objects.filter(status="completed").aggregate(v=Coalesce(Sum("amount"), ZERO))["v"],
            "subscription_revenue_total": SubscriptionInvoice.objects.filter(status="paid").aggregate(v=Coalesce(Sum("amount"), ZERO))["v"],
            "subscriptions_due": SubscriptionInvoice.objects.filter(status="due").aggregate(v=Coalesce(Sum("amount"), ZERO))["v"],
            "active_subscriptions": live.count(),
            "expired_subscriptions": Subscription.objects.filter(status=Subscription.Status.EXPIRED).count(),
            "expiring_soon": live.filter(ends_on__lte=today + timedelta(days=14)).count(),
            "modules": module_usage,
            "plans": list(live.values("plan__name").annotate(count=Count("pk")).order_by("-count")),
            "months": [{"month": m, "label": f"{m[5:]}/{m[2:4]}", "hospitals": signups.get(m, 0), "revenue": revenue.get(m, 0),
                        "subscription_revenue": sub_revenue.get(m, 0)} for m in months],
            "health": {"database": "ok", "database_ms": db_ms, "server_time": timezone.now()},
            "recent_activity": AuditLogSerializer(AuditLog.objects.select_related("user")[:12], many=True).data,
        })


# ============================================================================ a hospital's own settings
class HospitalProfileView(APIView):
    """The signed-in user's hospital (platform staff: the hospital selected with X-Tenant)."""

    rbac_perms = {"read": "staff", "update": "hospital.settings"}

    def _tenant(self, request):
        if request.tenant is None:
            raise ValidationError({"detail": "Choose a hospital first."})
        return request.tenant

    def get(self, request):
        tenant = self._tenant(request)
        sub = Subscription.objects.filter(tenant=tenant, status__in=Subscription.LIVE).select_related("plan").first()
        return Response({**HospitalProfileSerializer(tenant).data, "modules": sorted(enabled_modules(tenant)),
                         "subscription": SubscriptionSerializer(sub).data if sub else None,
                         "branches": BranchSerializer(tenant.branches.filter(is_active=True), many=True).data})

    def patch(self, request):
        tenant = self._tenant(request)
        serializer = HospitalProfileSerializer(tenant, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        log_action(request, AuditLog.Action.UPDATE, tenant, module="hospital", message="Hospital profile updated")
        return self.get(request)


class BranchViewSet(TenantViewSetMixin, viewsets.ModelViewSet):
    serializer_class = BranchSerializer
    filterset_fields = ["is_active"]
    search_fields = ["name", "code", "city"]
    pagination_class = None
    rbac_perms = {"read": "branches.view", "*": "branches.manage"}

    def get_queryset(self):
        return Branch.objects.select_related("tenant").annotate(staff_count=Count("users", distinct=True)).order_by("-is_main", "name")

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "tenant": getattr(self.request, "tenant", None)}

    def perform_create(self, serializer):
        tenant = self.require_tenant()
        services.check_branch_limit(tenant)
        serializer.save(tenant=tenant)
        log_action(self.request, AuditLog.Action.CREATE, serializer.instance, module="hospital")

    def perform_update(self, serializer):
        serializer.save()
        log_action(self.request, AuditLog.Action.UPDATE, serializer.instance, module="hospital")

    def destroy(self, request, *args, **kwargs):
        branch = self.get_object()
        if branch.is_main:
            return Response({"detail": "The main branch can't be deleted."}, status=status.HTTP_400_BAD_REQUEST)
        from django.db.models import ProtectedError

        try:
            branch.delete()
        except ProtectedError:
            return Response({"detail": "This branch has records. Close it instead of deleting."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MySubscriptionView(APIView):
    """A hospital's plan, enabled modules (with the full catalog) and subscription invoices."""

    rbac_perms = {"read": "subscription.view"}

    def get(self, request):
        tenant = request.tenant
        if tenant is None:
            raise ValidationError({"detail": "Choose a hospital first."})
        sub = Subscription.objects.filter(tenant=tenant, status__in=Subscription.LIVE).select_related("plan").first()
        enabled = enabled_modules(tenant)
        from accounts.models import User

        return Response({
            "subscription": SubscriptionSerializer(sub).data if sub else None,
            "modules": [{**ModuleSerializer(m).data, "enabled": m.code in enabled} for m in Module.objects.all()],
            "usage": {
                "users": User.objects.filter(tenant=tenant, is_staff=True, is_active=True).count(),
                "branches": Branch.objects.filter(tenant=tenant, is_active=True).count(),
            },
            "invoices": SubscriptionInvoiceSerializer(SubscriptionInvoice.objects.filter(tenant=tenant).select_related("subscription__plan")[:24], many=True).data,
        })
