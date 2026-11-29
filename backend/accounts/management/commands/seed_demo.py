import random
from datetime import timedelta

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import User

FIRST = ["Ahmed", "Fatima", "Yusuf", "Aisha", "Omar", "Maryam", "Bilal", "Khadija", "Hamza", "Zainab",
         "Ibrahim", "Safiya", "Ali", "Hafsa", "Usman", "Sumaya", "Idris", "Ruqayya", "Tariq", "Amina"]
LAST = ["Rahman", "Hassan", "Karim", "Siddiqui", "Malik", "Hussain", "Qureshi", "Farooq", "Ansari", "Haque"]
COUNTRIES = ["Bangladesh", "Pakistan", "Saudi Arabia", "Egypt", "Malaysia", "Turkey", "Indonesia", "UK"]


class Command(BaseCommand):
    help = "Create a dev admin account and demo app users (local development only)."

    def add_arguments(self, parser):
        parser.add_argument("--users", type=int, default=30)
        parser.add_argument("--admin-email", default="admin@hospitalmanagementsystem.com")
        parser.add_argument("--admin-password", default="Admin@12345")

    def handle(self, *args, **opts):
        email = opts["admin_email"]
        if not User.objects.filter(email=email).exists():
            User.objects.create_superuser(email=email, password=opts["admin_password"], full_name="Super Admin")
            self.stdout.write(self.style.SUCCESS(f"Admin created: {email}"))
        else:
            self.stdout.write(f"Admin already exists: {email}")

        now = timezone.now()
        created = 0
        for i in range(opts["users"]):
            first, last = random.choice(FIRST), random.choice(LAST)
            user_email = f"{first.lower()}.{last.lower()}{i}@example.com"
            if User.objects.filter(email=user_email).exists():
                continue
            User.objects.create_user(
                email=user_email,
                password=None,
                full_name=f"{first} {last}",
                phone=f"+8801{random.randint(300000000, 999999999)}",
                gender=random.choice(["male", "female"]),
                country=random.choice(COUNTRIES),
                is_active=random.random() > 0.12,
                date_joined=now - timedelta(days=random.randint(0, 175)),
            )
            created += 1
        self.stdout.write(self.style.SUCCESS(f"Demo users created: {created}"))

        call_command("seed_hospitals", stdout=self.stdout)
        call_command("seed_hms", stdout=self.stdout)
        call_command("seed_map", stdout=self.stdout)
        call_command("seed_ambulances", stdout=self.stdout)
