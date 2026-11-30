"""Keep the permission catalog and built-in roles in the database in step with accounts.rbac."""
from django.db import transaction


def sync_rbac(**kwargs):
    from .models import Permission, Role
    from .rbac import DEFAULT_ROLES, PERMISSIONS

    with transaction.atomic():
        new_codes = set()
        for code, module, label in PERMISSIONS:
            perm, created = Permission.objects.update_or_create(code=code, defaults={"module": module, "label": label})
            if created:
                new_codes.add(code)
        Permission.objects.exclude(code__in=[c for c, _, _ in PERMISSIONS]).delete()

        by_code = {p.code: p for p in Permission.objects.all()}
        for code, (name, description, perms) in DEFAULT_ROLES.items():
            role, created = Role.objects.get_or_create(
                code=code, tenant=None, defaults={"name": name, "description": description, "is_system": True},
            )
            if created:
                role.permissions.set([by_code[c] for c in perms])
            elif code == "super_admin":
                role.permissions.set(by_code.values())  # Super Admin always has everything
            else:
                # Grant only permissions that did not exist before, so admin edits to the role are kept.
                role.permissions.add(*[by_code[c] for c in perms if c in new_codes])

        from .models import User

        User.objects.filter(is_superuser=True, role__isnull=True).update(
            role=Role.objects.get(code="super_admin", tenant=None), is_staff=True,
        )
