from django.apps import AppConfig
from django.db.models.signals import post_migrate


class TenancyConfig(AppConfig):
    name = "tenancy"
    verbose_name = "Hospitals, branches & subscriptions"

    def ready(self):
        from .catalog import sync_catalog

        post_migrate.connect(sync_catalog, sender=self, dispatch_uid="tenancy.sync_catalog")
