"""Starter price list and tax rates. Safe to rerun: existing codes are left as they are."""
from decimal import Decimal

from django.core.management.base import BaseCommand

from billing.models import ServiceCharge, TaxRate

SERVICES = [
    ("REG", "Registration / card fee", "service", 100),
    ("ER-FEE", "Emergency consultation", "consultation", 1000),
    ("DRESS-S", "Dressing (small)", "procedure", 300),
    ("DRESS-L", "Dressing (large)", "procedure", 700),
    ("INJ", "Injection / IV cannula", "procedure", 200),
    ("NEB", "Nebulization", "procedure", 250),
    ("ECG", "ECG (12-lead)", "procedure", 500),
    ("OXY-HR", "Oxygen (per hour)", "service", 150),
    ("XR-CH", "X-ray chest PA view", "imaging", 600),
    ("USG-WA", "Ultrasound whole abdomen", "imaging", 1800),
    ("CT-HD", "CT scan head", "imaging", 5000),
    ("OT-MIN", "Minor OT charge", "procedure", 3000),
    ("OT-MAJ", "Major OT charge", "procedure", 15000),
    ("ANES", "Anaesthesia fee", "procedure", 5000),
    ("NURS-D", "Nursing care (per day)", "service", 500),
    ("DIET-D", "Diet (per day)", "service", 400),
    ("AMB-IN", "Ambulance (city)", "ambulance", 1500),
]


class Command(BaseCommand):
    help = "Create a starter price list and tax rates."

    def handle(self, *args, **opts):
        created = 0
        for code, name, category, price in SERVICES:
            _, new = ServiceCharge.objects.get_or_create(code=code, defaults={"name": name, "category": category, "price": Decimal(price)})
            created += new
        TaxRate.objects.get_or_create(name="No VAT", defaults={"percent": Decimal("0"), "is_default": not TaxRate.objects.filter(is_default=True).exists()})
        TaxRate.objects.get_or_create(name="VAT 5%", defaults={"percent": Decimal("5")})
        TaxRate.objects.get_or_create(name="VAT 15%", defaults={"percent": Decimal("15")})
        self.stdout.write(self.style.SUCCESS(f"Added {created} services; tax rates ready."))
