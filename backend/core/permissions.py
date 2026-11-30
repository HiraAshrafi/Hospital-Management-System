"""
Role-based access control for the staff API.

Every staff view declares `rbac_perms`, a dict that maps an action to the permission code it needs:

    rbac_perms = {
        "read": "patients.view",            # list, retrieve and any GET action
        "create": "patients.create",
        "update": "patients.update",        # update, partial_update
        "delete": "patients.delete",
        "documents": "patients.view_medical",  # a custom @action, by name
    }

Lookup order: the exact action name, then its group (read / create / update / delete), then "*".
A view without `rbac_perms` is open to superusers only, so nothing is exposed by accident.
Superusers pass every check. Users must be active staff to use the staff API at all.
"""
from rest_framework.permissions import SAFE_METHODS, BasePermission

ACTION_GROUPS = {
    "list": "read",
    "retrieve": "read",
    "create": "create",
    "update": "update",
    "partial_update": "update",
    "destroy": "delete",
}
METHOD_GROUPS = {"POST": "create", "PUT": "update", "PATCH": "update", "DELETE": "delete"}


def user_permission_codes(user) -> frozenset:
    """All permission codes the user holds through their role (cached on the user object for the request)."""
    if not user or not user.is_authenticated:
        return frozenset()
    cached = getattr(user, "_rbac_codes", None)
    if cached is not None:
        return cached
    if user.is_superuser:
        from accounts.models import Permission

        codes = frozenset(Permission.objects.values_list("code", flat=True))
    elif user.role_id and user.role.is_active:
        codes = frozenset(user.role.permissions.values_list("code", flat=True))
    else:
        codes = frozenset()
    user._rbac_codes = codes
    return codes


def has_perm_code(user, code: str) -> bool:
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser:
        return True
    return code in user_permission_codes(user)


def required_permission(view, request):
    perms = getattr(view, "rbac_perms", None)
    if perms is None:
        return None
    action = getattr(view, "action", None)
    if action and action in perms:
        return perms[action]
    if action in ACTION_GROUPS:
        group = ACTION_GROUPS[action]
    elif request.method in SAFE_METHODS:
        group = "read"
    else:
        group = METHOD_GROUPS.get(request.method, "update")
    return perms.get(group, perms.get("*"))


class RolePermission(BasePermission):
    """
    Staff API gate, in order: active staff → hospital context (core.tenancy.activate) → platform-only views →
    module licence (`required_module`) → role permission (`rbac_perms`).
    """

    message = "Your role does not allow this action."

    def has_permission(self, request, view):
        from django.core.exceptions import ObjectDoesNotExist
        from rest_framework.exceptions import PermissionDenied

        from .tenancy import activate, enabled_modules

        user = request.user
        if not (user and user.is_authenticated and user.is_active and user.is_staff):
            return False
        try:
            activate(request)
        except ObjectDoesNotExist:
            return False

        if getattr(view, "platform_only", False) and not request.is_platform:
            raise PermissionDenied("Only platform administrators can do this.")

        module = getattr(view, "required_module", None)
        if module and request.tenant is not None and module not in enabled_modules(request.tenant):
            raise PermissionDenied("This module is not part of your hospital's subscription.")

        if user.is_superuser:
            return True
        code = required_permission(view, request)
        if code is None:
            return False
        if code == "staff":  # any active staff member, e.g. their own notifications
            return True
        return has_perm_code(user, code)


class IsActiveStaff(BasePermission):
    """For endpoints every staff member needs (own profile, own notifications)."""

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_active and user.is_staff)
