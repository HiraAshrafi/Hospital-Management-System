import random
from decimal import Decimal

from django.core.management.base import BaseCommand

from accounts.models import User
from hms.models import Doctor
from hospitals.models import Hospital

# Fictional demo hospitals placed in real Dhaka-area neighbourhoods (approximate centre points).
# name, type, area, latitude, longitude, beds, emergency
DHAKA_HOSPITALS = [
    ("Northstar General Hospital", "general", "Dhanmondi", 23.7465, 90.3760, 420, True),
    ("Riverside Teaching Hospital", "teaching", "Shahbagh", 23.7389, 90.3956, 680, True),
    ("Summit Heart & Vascular Center", "specialty", "Panthapath", 23.7510, 90.3870, 145, True),
    ("Lakeview Medical Center", "general", "Gulshan", 23.7925, 90.4078, 300, True),
    ("Greenleaf Children's Hospital", "children", "Mohammadpur", 23.7662, 90.3589, 210, True),
    ("Crescent Maternity Hospital", "maternity", "Mirpur", 23.8223, 90.3654, 160, False),
    ("Skyline Specialized Hospital", "specialty", "Uttara", 23.8759, 90.3795, 250, True),
    ("Unity Diagnostic & Clinic", "clinic", "Bashundhara", 23.8193, 90.4526, 30, False),
    ("Meridian Eye & ENT Hospital", "specialty", "Shyamoli", 23.7748, 90.3654, 90, False),
    ("Harmony Mental Health Center", "psychiatric", "Agargaon", 23.7779, 90.3800, 80, False),
    ("Cityline Emergency Hospital", "general", "Motijheel", 23.7330, 90.4172, 190, True),
    ("Orchid Women's & General Hospital", "general", "Badda", 23.7806, 90.4265, 140, True),
    ("Eastgate Community Hospital", "general", "Khilgaon", 23.7516, 90.4274, 120, True),
    ("Old Town Medical College Hospital", "teaching", "Lalbagh", 23.7190, 90.3880, 500, True),
    ("Savar Regional Hospital", "general", "Savar", 23.8583, 90.2667, 200, True),
    ("Gazipur Care Hospital", "general", "Gazipur", 23.9999, 90.4203, 180, True),
    ("Narayanganj City Hospital", "general", "Narayanganj", 23.6238, 90.5000, 220, True),
]

SPECIALTIES_BY_TYPE = {
    "general": ["Internal medicine", "Surgery", "Cardiology", "Pediatrics"],
    "teaching": ["Internal medicine", "Surgery", "Neurology", "Orthopedics"],
    "specialty": ["Cardiology", "Ophthalmology", "ENT"],
    "children": ["Pediatrics", "Neonatology"],
    "maternity": ["Gynecology & Obstetrics", "Neonatology"],
    "clinic": ["General practice", "Diagnostics"],
    "psychiatric": ["Psychiatry", "Counselling"],
}


def designation_for(years):
    if years >= 20:
        return "Professor"
    if years >= 15:
        return "Associate Professor"
    if years >= 10:
        return random.choice(["Assistant Professor", "Senior Consultant"])
    if years >= 5:
        return "Consultant"
    return "Medical Officer"


def jitter(value, spread=0.004):
    return Decimal(str(round(value + random.uniform(-spread, spread), 6)))


class Command(BaseCommand):
    help = "Add demo Dhaka hospitals with map positions and give doctors a chamber, designation and position."

    def handle(self, *args, **opts):
        admin = User.objects.filter(is_superuser=True).order_by("id").first()

        created = 0
        for name, kind, area, lat, lng, beds, emergency in DHAKA_HOSPITALS:
            hospital, is_new = Hospital.objects.get_or_create(
                name=name,
                defaults={
                    "hospital_type": kind, "street": f"{area}", "city": "Dhaka" if area not in ("Savar", "Gazipur", "Narayanganj") else area,
                    "state": "Dhaka Division", "country": "Bangladesh",
                    "phone": f"+880 2 {random.randint(41000000, 99999999)}",
                    "email": f"info@{name.lower().split()[0]}.example.org",
                    "bed_capacity": beds, "emergency_available": emergency,
                    "operating_hours": "24/7" if emergency else "Sat–Thu, 08:00–22:00",
                    "services": ["Outpatient care", "Laboratory"] + (["Emergency care"] if emergency else []),
                    "specialties": SPECIALTIES_BY_TYPE[kind],
                    "latitude": Decimal(str(lat)), "longitude": Decimal(str(lng)), "created_by": admin,
                },
            )
            created += is_new
            if hospital.latitude is None:
                hospital.latitude, hospital.longitude = Decimal(str(lat)), Decimal(str(lng))
                hospital.save(update_fields=["latitude", "longitude", "updated_at"])
        self.stdout.write(self.style.SUCCESS(f"Dhaka demo hospitals created: {created}"))

        places = [(name, area, lat, lng) for name, _, area, lat, lng, _, _ in DHAKA_HOSPITALS]
        placed = 0
        for doctor in Doctor.objects.all():
            changed = []
            if not doctor.designation:
                doctor.designation = designation_for(doctor.experience_years)
                changed.append("designation")
            if doctor.latitude is None:
                name, area, lat, lng = random.choice(places)
                doctor.chamber = doctor.chamber or f"{name}, {area}"
                doctor.latitude, doctor.longitude = jitter(lat), jitter(lng)
                changed += ["chamber", "latitude", "longitude"]
                placed += 1
            if changed:
                doctor.save(update_fields=changed + ["updated_at"])
        self.stdout.write(self.style.SUCCESS(f"Doctors placed on the map: {placed}"))
