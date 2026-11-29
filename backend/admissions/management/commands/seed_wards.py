"""Create a typical ward and bed layout. Does nothing if wards already exist. --demo also admits a few patients."""
import random
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from hms.models import Department, Doctor, Patient

from admissions import services
from admissions.models import Bed, Ward

WARDS = [
    # name, type, gender, floor, rate, prefix, beds, bed_type, department
    ("General Ward (Male)", "general", "male", "2nd floor, Block A", 800, "GM-", 20, "standard", "General Medicine"),
    ("General Ward (Female)", "general", "female", "2nd floor, Block B", 800, "GF-", 20, "standard", "General Medicine"),
    ("Private Cabins", "private", "any", "4th floor", 3500, "C-", 12, "standard", None),
    ("Semi-private Rooms", "semi_private", "any", "3rd floor", 1800, "S-", 10, "standard", None),
    ("ICU", "icu", "any", "1st floor", 9000, "ICU-", 8, "ventilator", None),
    ("CCU (Cardiac)", "ccu", "any", "1st floor", 8000, "CCU-", 6, "icu", "Cardiology"),
    ("NICU", "nicu", "any", "5th floor", 6000, "N-", 6, "pediatric", "Pediatrics"),
    ("Maternity Ward", "maternity", "female", "5th floor", 2000, "M-", 10, "maternity", "Gynecology & Obstetrics"),
    ("Emergency Observation", "emergency", "any", "Ground floor", 1500, "ER-", 8, "oxygen", "Emergency"),
]

REASONS = ["Pneumonia", "Dengue fever", "Road traffic accident", "Chest pain", "Diabetic ketoacidosis", "Post-operative care",
           "Acute gastroenteritis", "Stroke", "Asthma attack", "Labour", "Typhoid fever", "Head injury"]


class Command(BaseCommand):
    help = "Create wards and beds (and with --demo, a few sample admissions)."

    def add_arguments(self, parser):
        parser.add_argument("--demo", action="store_true", help="Also admit some existing patients for a realistic demo")

    @transaction.atomic
    def handle(self, *args, **opts):
        if Ward.objects.exists():
            self.stdout.write("Wards already exist; nothing created.")
        else:
            for name, wtype, gender, floor, rate, prefix, count, bed_type, dept in WARDS:
                ward = Ward.objects.create(name=name, ward_type=wtype, gender=gender, floor=floor, daily_rate=rate,
                                           department=Department.objects.filter(name=dept).first() if dept else None)
                Bed.objects.bulk_create([Bed(ward=ward, number=f"{prefix}{i:02d}", bed_type=bed_type) for i in range(1, count + 1)])
            self.stdout.write(self.style.SUCCESS(f"Created {Ward.objects.count()} wards and {Bed.objects.count()} beds."))

        if not opts["demo"]:
            return
        rng = random.Random(7)
        doctors = list(Doctor.objects.filter(is_active=True))
        patients = list(Patient.objects.filter(admissions__isnull=True)[:60])
        rng.shuffle(patients)
        admitted = 0
        for patient in patients[:18]:
            beds = [b for b in Bed.objects.filter(status="available", is_active=True).select_related("ward")
                    if b.ward.gender in ("any", patient.gender or "any") and not (b.ward.ward_type == "nicu")]
            if not beds or not doctors:
                break
            bed = rng.choice(beds)
            when = timezone.now() - timedelta(days=rng.randint(0, 6), hours=rng.randint(0, 20))
            adm = services.admit(patient=patient, doctor=rng.choice(doctors), bed_id=bed.pk, user=None,
                                 reason=rng.choice(REASONS), admitted_at=when,
                                 admission_type="emergency" if bed.ward.ward_type in ("emergency", "icu") else "planned",
                                 expected_discharge=timezone.localdate() + timedelta(days=rng.randint(0, 5)),
                                 notes="Demo admission")
            adm.bed_assignments.update(started_at=when)
            admitted += 1
        # A few finished stays for length-of-stay and discharge stats.
        for patient in patients[18:30]:
            beds = [b for b in Bed.objects.filter(status__in=["available", "cleaning"], is_active=True, ward__ward_type="general").select_related("ward")
                    if b.ward.gender == (patient.gender or "male")]
            if not beds:
                continue
            bed = rng.choice(beds)
            Bed.objects.filter(pk=bed.pk).update(status="available")
            start = timezone.now() - timedelta(days=rng.randint(8, 28))
            adm = services.admit(patient=patient, doctor=rng.choice(doctors), bed_id=bed.pk, user=None,
                                 reason=rng.choice(REASONS), admitted_at=start, notes="Demo admission")
            adm.bed_assignments.update(started_at=start)
            services.discharge(adm, user=None, discharge_type=rng.choice(["recovered", "improved", "improved", "referred"]),
                               when=start + timedelta(days=rng.randint(2, 7)), discharge_summary="Demo discharge")
            Bed.objects.filter(pk=bed.pk).update(status="available")
        self.stdout.write(self.style.SUCCESS(f"Demo: {admitted} patients currently admitted, plus some discharged stays."))
