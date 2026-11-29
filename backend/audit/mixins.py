from django.db import transaction

from .models import AuditLog
from .services import diff, log_action, snapshot


class AuditedViewSetMixin:
    """
    Writes an audit entry for create / update / delete on a ModelViewSet.
    Set `audit_module` (e.g. "patients"). If the model is a SoftDeleteModel, delete archives the row instead.
    """

    audit_module = ""

    def perform_create(self, serializer):
        with transaction.atomic():
            self._save_create(serializer)
            log_action(self.request, AuditLog.Action.CREATE, serializer.instance, module=self.audit_module,
                       changes={k: [None, v] for k, v in snapshot(serializer.instance).items() if v not in (None, "", [], {})})

    def _save_create(self, serializer):
        serializer.save()

    def perform_update(self, serializer):
        before = snapshot(serializer.instance)
        with transaction.atomic():
            self._save_update(serializer)
            changes = diff(before, snapshot(serializer.instance))
            if changes:
                log_action(self.request, AuditLog.Action.UPDATE, serializer.instance, module=self.audit_module, changes=changes)

    def _save_update(self, serializer):
        serializer.save()

    def perform_destroy(self, instance):
        pk, text = instance.pk, str(instance)  # a hard delete clears instance.pk
        with transaction.atomic():
            if hasattr(instance, "soft_delete"):
                instance.soft_delete(self.request.user)
            else:
                instance.delete()
            log_action(self.request, AuditLog.Action.DELETE, instance, module=self.audit_module,
                       object_id=pk, object_repr=text)
