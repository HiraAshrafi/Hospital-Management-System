import random
import re
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import User
from hospitals.models import Hospital, HospitalRequest

HOSPITALS = [
    ("Northstar General Hospital", "general", "Dhaka", "Bangladesh", 420),
    ("Riverside Teaching Hospital", "teaching", "Dhaka", "Bangladesh", 680),
    ("Greenfield Children's Hospital", "children", "Chattogram", "Bangladesh", 210),
    ("Harborview Maternity Hospital", "maternity", "Sylhet", "Bangladesh", 160),
    ("Summit Heart & Vascular Center", "specialty", "Dhaka", "Bangladesh", 145),
    ("Lakeside Community Hospital", "general", "Rajshahi", "Bangladesh", 280),
    ("Brightpath Mental Health Center", "psychiatric", "Khulna", "Bangladesh", 95),
    ("Westbridge Urgent Care Clinic", "clinic", "London", "United Kingdom", 24),
]
NEW_SUBMISSIONS = [
    ("Cedar Grove Community Hospital", "general", "Barishal", "Bangladesh", 120),
    ("Pioneer Women's Health Hospital", "maternity", "Islamabad", "Pakistan", 90),
]
SERVICES = ["Emergency care", "Outpatient care", "Diagnostic imaging", "Laboratory"]
SPECIALTIES = ["Cardiology", "Internal medicine", "Pediatrics", "Orthopedics"]


def slug(name):
    return re.sub(r"[^a-z0-9]+", "", name.lower())[:30]


class Command(BaseCommand):
    help = "Create demo hospitals and management requests (local development only). Safe to rerun."

    def handle(self, *args, **opts):
        now = timezone.now()
        admin = User.objects.filter(is_superuser=True).order_by("id").first()
        app_users = list(User.objects.filter(is_staff=False, is_active=True))
        created = []

        for name, hospital_type, city, country, beds in HOSPITALS:
            hospital, is_new = Hospital.objects.get_or_create(
                name=name,
                city=city,
                defaults=self._details(hospital_type, country, beds, created_by=admin),
            )
            if is_new:
                created.append(hospital)
                Hospital.objects.filter(pk=hospital.pk).update(
                    created_at=now - timedelta(days=random.randint(20, 170))
                )
        self.stdout.write(self.style.SUCCESS(f"Demo hospitals created: {len(created)}"))

        if not created:
            return
        if not app_users:
            self.stdout.write("No app users found; run seed_demo first to also get demo hospital requests.")
            return

        random.shuffle(created)
        plan = ["approved"] * 3 + ["pending"] * 4 + ["rejected"]
        for hospital, outcome in zip(created, plan):
            user = random.choice(app_users)
            self._request(hospital, user, HospitalRequest.Type.MANAGER, outcome, admin, now)

        requests_created = 0
        for name, hospital_type, city, country, beds in NEW_SUBMISSIONS:
            hospital, is_new = Hospital.objects.get_or_create(
                name=name,
                city=city,
                defaults={
                    **self._details(hospital_type, country, beds, created_by=random.choice(app_users)),
                    "is_active": False,
                },
            )
            if is_new:
                requests_created += self._request(
                    hospital,
                    random.choice(app_users),
                    HospitalRequest.Type.NEW_HOSPITAL,
                    "pending",
                    admin,
                    now,
                )
        self.stdout.write(self.style.SUCCESS(f"Demo hospital requests created: {requests_created}"))

    @staticmethod
    def _details(hospital_type, country, beds, created_by):
        key = slug(hospital_type)
        return {
            "hospital_type": hospital_type,
            "country": country,
            "street": f"{random.randint(1, 180)} Health Avenue",
            "phone": f"+880 1{random.randint(300000000, 999999999)}" if country == "Bangladesh"
                     else f"+{random.randint(1, 99)} {random.randint(100000000, 999999999)}",
            "email": f"info@{key}-hospital.example.org",
            "website": f"https://{key}-hospital.example.org",
            "services": random.sample(SERVICES, k=2),
            "specialties": random.sample(SPECIALTIES, k=2),
            "emergency_available": random.choice([True, False]),
            "bed_capacity": beds,
            "operating_hours": "24/7" if hospital_type == "general" else "08:00–20:00",
            "created_by": created_by,
        }

    @staticmethod
    def _request(hospital, user, request_type, outcome, admin, now):
        first, _, last = user.full_name.partition(" ")
        created_at = now - timedelta(days=random.randint(0, 18), hours=random.randint(0, 23))
        hospital_request = HospitalRequest.objects.create(
            hospital=hospital,
            user=user,
            type=request_type,
            first_name=first or "Demo",
            last_name=last,
            status=outcome,
            reviewed_by=admin if outcome != "pending" else None,
            reviewed_at=created_at + timedelta(hours=6) if outcome != "pending" else None,
            admin_note="Could not verify the request with the hospital." if outcome == "rejected" else "",
        )
        HospitalRequest.objects.filter(pk=hospital_request.pk).update(created_at=created_at)
        if outcome == "approved":
            hospital.manager = user
            hospital.manager_assigned_at = hospital_request.reviewed_at
            hospital.save(update_fields=["manager", "manager_assigned_at", "updated_at"])
        return 1
