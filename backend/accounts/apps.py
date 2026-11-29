from django.apps import AppConfig
from django.db.models.signals import post_migrate


class AccountsConfig(AppConfig):
    name = "accounts"

    def ready(self):
        from .signals import sync_rbac

        post_migrate.connect(sync_rbac, sender=self, dispatch_uid="accounts.sync_rbac")
