"""Create in-app notifications. Email/SMS/push channels can be added here later without touching callers."""
from django.contrib.auth import get_user_model
from django.db.models import Q

from .models import Notification


def notify(recipients, title, *, body="", link="", category=Notification.Category.SYSTEM, level=Notification.Level.INFO):
    users = [u for u in recipients if u is not None and u.is_active]
    seen, rows = set(), []
    for user in users:
        if user.pk in seen:
            continue
        seen.add(user.pk)
        rows.append(Notification(recipient=user, title=title[:150], body=body[:500], link=link[:255],
                                 category=category, level=level))
    return Notification.objects.bulk_create(rows)


def staff_with_permission(code):
    """Active staff whose role grants `code` (superusers included)."""
    User = get_user_model()
    return User.objects.filter(is_active=True, is_staff=True).filter(
        Q(is_superuser=True) | Q(role__is_active=True, role__permissions__code=code)
    ).distinct()


def notify_permission(code, title, **kwargs):
    return notify(staff_with_permission(code), title, **kwargs)
