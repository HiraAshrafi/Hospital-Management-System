"""Put an existing hospital on a plan: subscribe_hospital demo enterprise --cycle yearly"""
from django.core.management.base import BaseCommand, CommandError

from tenancy.models import Tenant
from tenancy.services import plan_for, start_subscription


class Command(BaseCommand):
    help = "Start a subscription for a hospital (replaces any current one)."

    def add_arguments(self, parser):
        parser.add_argument("slug")
        parser.add_argument("plan", choices=["starter", "professional", "enterprise", "custom"])
        parser.add_argument("--cycle", choices=["monthly", "yearly"], default="monthly")
        parser.add_argument("--no-invoice", action="store_true")

    def handle(self, slug, plan, cycle, no_invoice, **opts):
        tenant = Tenant.objects.filter(slug=slug).first()
        if tenant is None:
            raise CommandError(f"No hospital with slug '{slug}'.")
        sub = start_subscription(tenant, plan_for(plan), cycle=cycle, invoice=not no_invoice)
        self.stdout.write(self.style.SUCCESS(
            f"{tenant.name}: {sub.plan.name} ({sub.get_cycle_display()}) until {sub.ends_on}, {sub.modules.count()} modules."))
