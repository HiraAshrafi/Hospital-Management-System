"""Run once a day (cron / scheduler): renew auto-renewing subscriptions and expire the rest."""
from django.core.management.base import BaseCommand

from tenancy.services import expire_overdue


class Command(BaseCommand):
    help = "Renew or expire subscriptions whose period has ended."

    def handle(self, *args, **opts):
        renewed, expired = expire_overdue()
        self.stdout.write(f"Renewed {renewed}, expired {expired}.")
