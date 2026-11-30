"""
Tenant isolation, applied in layers:

1. Models: hospital-owned rows inherit TenantOwnedModel (non-null tenant). Child rows copy their parent's tenant and
   refuse to save if related rows belong to another hospital.
2. Requests: RolePermission calls `activate(request)`, which sets request.tenant / request.branch_ids and the
   PostgreSQL session setting `app.tenant_id` used by row-level security policies.
3. Views: TenantViewSetMixin filters every queryset by tenant (and branch where rows have one).
4. Serializers: TenantModelSerializer limits every related-object field to the current tenant and stamps new rows.
"""
from functools import lru_cache

from django.db import connection, models
from django.db.models import Q
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

TENANT_HEADER = "HTTP_X_TENANT"
BRANCH_HEADER = "HTTP_X_BRANCH"


# --------------------------------------------------------------------------- models
class TenantOwnedModel(models.Model):
    """Base for every hospital-owned table."""

    tenant = models.ForeignKey("tenancy.Tenant", on_delete=models.PROTECT, related_name="+")

    # Field whose tenant this row inherits (e.g. "patient" for an appointment). None for root records.
    tenant_parent = None
    # Other foreign keys that must belong to the same tenant.
    tenant_related = ()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        derived = False
        if self.tenant_id is None and self.tenant_parent:
            parent = getattr(self, self.tenant_parent, None)
            if parent is not None:
                self.tenant_id = parent.tenant_id
                derived = True
        self.check_same_tenant(skip_parent=derived)
        super().save(*args, **kwargs)

    def check_same_tenant(self, skip_parent=False):
        names = () if (skip_parent or not self.tenant_parent) else (self.tenant_parent,)
        for name in names + tuple(self.tenant_related):
            field = self._meta.get_field(name)
            related_id = getattr(self, field.attname, None)
            if related_id is None:
                continue
            owner = field.related_model._base_manager.filter(pk=related_id).values_list("tenant_id", flat=True).first()
            if owner is not None and self.tenant_id is not None and owner != self.tenant_id:
                raise ValidationError({name: "This record belongs to another hospital."})


def tenant_field_name(model):
    try:
        model._meta.get_field("tenant")
        return "tenant"
    except Exception:
        return None


# --------------------------------------------------------------------------- request context
def is_platform_user(user) -> bool:
    """Platform staff (Super Admin) are not tied to one hospital."""
    if not user or not user.is_authenticated or user.tenant_id is not None:
        return False
    return bool(user.is_superuser or (user.role_id and user.role.code == "super_admin"))


def set_db_tenant(tenant_id):
    """Row-level security context for this database session ('' = no tenant context)."""
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cur:
        cur.execute("SELECT set_config('app.tenant_id', %s, false)", [str(tenant_id or "")])
    connection.tenant_context_set = bool(tenant_id)


def activate(request):
    """Work out which hospital (and branches) this request acts for. Idempotent per request."""
    if getattr(request, "_tenancy_ready", False):
        return
    from tenancy.models import Branch, Tenant

    user = request.user
    request.is_platform = is_platform_user(user)
    request.tenant = None
    request.branch_ids = None  # None = all branches

    if user.tenant_id:
        tenant = Tenant.objects.filter(pk=user.tenant_id).first()
        if tenant is None or not tenant.is_active:
            raise PermissionDenied("Your hospital's account is suspended. Contact the platform administrator.")
        request.tenant = tenant
        allowed = list(user.branches.values_list("id", flat=True))
        request.branch_ids = allowed or None
    elif request.is_platform:
        wanted = request.META.get(TENANT_HEADER, "").strip()
        if wanted:
            tenant = Tenant.objects.filter(pk=wanted).first() if wanted.isdigit() else None
            if tenant is None:
                raise NotFound("Hospital not found.")
            request.tenant = tenant

    # Optional branch filter chosen in the UI (must be one the user may see).
    wanted_branch = request.META.get(BRANCH_HEADER, "").strip()
    if wanted_branch and request.tenant is not None:
        if not wanted_branch.isdigit() or not Branch.objects.filter(pk=wanted_branch, tenant=request.tenant).exists():
            raise NotFound("Branch not found.")
        if request.branch_ids is not None and int(wanted_branch) not in request.branch_ids:
            raise PermissionDenied("You don't have access to that branch.")
        request.branch_ids = [int(wanted_branch)]

    set_db_tenant(request.tenant.pk if request.tenant else None)
    request._tenancy_ready = True


# --------------------------------------------------------------------------- licensing
def enabled_modules(tenant) -> frozenset:
    """Module codes this hospital may use right now (core is always on)."""
    from tenancy.catalog import ALWAYS_ON
    from tenancy.models import Subscription

    if tenant is None:
        return frozenset()
    cached = getattr(tenant, "_enabled_modules", None)
    if cached is not None:
        return cached
    sub = Subscription.objects.filter(tenant=tenant, status__in=Subscription.LIVE).prefetch_related("modules").first()
    codes = set(ALWAYS_ON)
    if sub is not None and sub.is_current:
        codes.update(m.code for m in sub.modules.all())
    tenant._enabled_modules = frozenset(codes)
    return tenant._enabled_modules


def current_subscription(tenant):
    from tenancy.models import Subscription

    return Subscription.objects.filter(tenant=tenant, status__in=Subscription.LIVE).select_related("plan").first()


# --------------------------------------------------------------------------- views
class TenantViewSetMixin:
    """
    Scopes list/detail queries to the request's hospital (and branches). Put it first in the class bases.
    Platform staff without a selected hospital see every hospital's rows (read across tenants).
    """

    tenant_lookup = "tenant"
    branch_lookup = None  # e.g. "branch" for rows that belong to a branch

    def filter_queryset(self, queryset):
        return super().filter_queryset(scope_queryset(self.request, queryset, self.tenant_lookup, self.branch_lookup))

    def require_tenant(self):
        if getattr(self.request, "tenant", None) is None:
            raise ValidationError({"detail": "Choose a hospital first (platform staff: select one in the top bar)."})
        return self.request.tenant


def scope_queryset(request, queryset, tenant_lookup="tenant", branch_lookup=None):
    activate(request)
    tenant = getattr(request, "tenant", None)
    if tenant is not None:
        queryset = queryset.filter(**{tenant_lookup: tenant})
    elif not getattr(request, "is_platform", False):
        return queryset.none()
    branch_ids = getattr(request, "branch_ids", None)
    if branch_lookup and branch_ids is not None:
        queryset = queryset.filter(Q(**{f"{branch_lookup}__in": branch_ids}) | Q(**{f"{branch_lookup}__isnull": True}))
    return queryset


# --------------------------------------------------------------------------- serializers
@lru_cache(maxsize=None)
def _has_tenant(model) -> bool:
    return tenant_field_name(model) is not None


class TenantScopedSerializerMixin:
    """Related-object fields (single and many) only accept the current hospital's rows. Works on any serializer."""

    def get_fields(self):
        fields = super().get_fields()
        request = self.context.get("request")
        tenant = getattr(request, "tenant", None)
        if request is None or (tenant is None and getattr(request, "is_platform", False)):
            return fields
        for field in fields.values():
            relation = getattr(field, "child_relation", field)
            qs = getattr(relation, "queryset", None)
            if qs is not None and _has_tenant(qs.model):
                relation.queryset = qs.filter(tenant=tenant) if tenant is not None else qs.none()
        return fields


class TenantModelSerializer(TenantScopedSerializerMixin, serializers.ModelSerializer):
    """Scoped related fields, and new rows get the request's hospital stamped on them."""

    def create(self, validated_data):
        model = self.Meta.model
        request = self.context.get("request")
        if _has_tenant(model) and "tenant" not in validated_data:
            tenant = getattr(request, "tenant", None)
            if tenant is not None:
                validated_data["tenant"] = tenant
            elif not getattr(model, "tenant_parent", None):
                raise ValidationError({"detail": "Choose a hospital first (platform staff: select one in the top bar)."})
        return super().create(validated_data)


def default_branch(request, tenant=None):
    """Branch for a new record: the one selected/allowed for the user if exactly one, else the main branch."""
    from tenancy.models import Branch

    tenant = tenant or getattr(request, "tenant", None)
    if tenant is None:
        return None
    ids = getattr(request, "branch_ids", None) if request is not None else None
    if ids and len(ids) == 1:
        return Branch.objects.filter(pk=ids[0], tenant=tenant).first()
    profile = getattr(getattr(request, "user", None), "staff_profile", None) if request is not None else None
    if profile is not None and profile.branch_id and (ids is None or profile.branch_id in ids):
        return profile.branch
    return Branch.objects.filter(tenant=tenant, is_main=True).first()
