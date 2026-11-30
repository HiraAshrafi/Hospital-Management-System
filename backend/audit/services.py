"""Write audit entries. Call these from views; they never raise, so logging can't break a request."""
import datetime
import decimal
import logging
import uuid

from django.db.models import Model
from django.db.models.fields.files import FieldFile

from .models import AuditLog, LoginHistory

logger = logging.getLogger(__name__)

# Never written to the audit log, even as "changed".
SECRET_FIELDS = {"password", "token", "tracking_token", "code_hash", "secret", "api_key"}


def client_ip(request):
    """
    The client's IP for audit records. X-Forwarded-For is set by the client unless a proxy overwrites it, so it is
    only trusted when settings.TRUSTED_PROXY_COUNT says how many of our own proxies (e.g. nginx = 1) sit in front.
    The real client is then the address that many hops from the right; otherwise the direct peer (REMOTE_ADDR).
    """
    if request is None:
        return None
    from django.conf import settings

    hops = getattr(settings, "TRUSTED_PROXY_COUNT", 0)
    forwarded = [part.strip() for part in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if part.strip()]
    if hops > 0 and len(forwarded) >= hops:
        return forwarded[-hops] or None
    return request.META.get("REMOTE_ADDR") or None


def _user_agent(request):
    return (request.META.get("HTTP_USER_AGENT", "") if request is not None else "")[:255]


def _plain(value):
    """JSON-safe version of a field value."""
    if isinstance(value, Model):
        return value.pk
    if isinstance(value, (datetime.date, datetime.time, datetime.datetime)):
        return value.isoformat()
    if isinstance(value, (decimal.Decimal, uuid.UUID)):
        return str(value)
    if isinstance(value, FieldFile):
        return value.name or None
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


def snapshot(instance) -> dict:
    """Concrete field values of a model instance (FKs as ids), without secrets."""
    data = {}
    for field in instance._meta.concrete_fields:
        if field.name in SECRET_FIELDS:
            continue
        data[field.name] = _plain(getattr(instance, field.attname))
    return data


def diff(before: dict, after: dict) -> dict:
    return {
        key: [before.get(key), after.get(key)]
        for key in after
        if key not in ("updated_at",) and before.get(key) != after.get(key)
    }


def log_action(request, action, instance=None, *, module="", changes=None, message="", model_label="", object_id="", object_repr=""):
    try:
        user = getattr(request, "user", None) if request is not None else None
        user = user if getattr(user, "is_authenticated", False) else None
        AuditLog.objects.create(
            user=user,
            user_email=getattr(user, "email", "") or "",
            action=action,
            module=module,
            model=model_label or (instance._meta.label_lower if instance is not None else ""),
            object_id=str(object_id or (instance.pk if instance is not None else "")),
            object_repr=(object_repr or (str(instance) if instance is not None else ""))[:255],
            changes=changes or {},
            message=message[:255],
            ip_address=client_ip(request),
            user_agent=_user_agent(request),
        )
    except Exception:  # pragma: no cover - logging must never break the request
        logger.exception("Could not write audit log")


def record_login(request, email, *, user=None, success, reason="", channel=LoginHistory.Channel.ADMIN):
    try:
        LoginHistory.objects.create(
            user=user, email=(email or "")[:254], channel=channel, success=success, failure_reason=reason[:120],
            ip_address=client_ip(request), user_agent=_user_agent(request),
        )
    except Exception:  # pragma: no cover
        logger.exception("Could not write login history")
