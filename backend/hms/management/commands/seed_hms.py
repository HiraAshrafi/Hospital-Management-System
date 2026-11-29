import random
from datetime import date, datetime, time, timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import User
from hms.models import Appointment, Department, Doctor, Patient

# name, code, location, specialization, degree, common visit reasons
DEPARTMENTS = [
    ("Cardiology", "CARD", "Block A, 3rd floor", "Cardiologist", "FCPS (Cardiology)",
     ["Chest pain", "High blood pressure", "Palpitations", "ECG review"]),
    ("Neurology", "NEUR", "Block A, 4th floor", "Neurologist", "MD (Neurology)",
     ["Migraine", "Dizziness", "Numbness in hands", "Seizure follow-up"]),
    ("Orthopedics", "ORTH", "Block B, 2nd floor", "Orthopedic Surgeon", "MS (Orthopedics)",
     ["Knee pain", "Back pain", "Fracture follow-up", "Shoulder injury"]),
    ("Pediatrics", "PED", "Block C, 1st floor", "Pediatrician", "FCPS (Pediatrics)",
     ["Child fever", "Vaccination", "Growth check-up", "Cough and cold"]),
    ("Gynecology & Obstetrics", "GYN", "Block C, 2nd floor", "Gynecologist", "FCPS (Gynae & Obs)",
     ["Antenatal check-up", "Irregular periods", "Ultrasound review", "Post-natal check-up"]),
    ("Dermatology", "DERM", "Block B, 1st floor", "Dermatologist", "DDV",
     ["Skin rash", "Acne", "Eczema", "Hair loss"]),
    ("ENT", "ENT", "Block B, 3rd floor", "ENT Specialist", "MS (ENT)",
     ["Ear pain", "Sinusitis", "Sore throat", "Hearing problem"]),
    ("Ophthalmology", "OPH", "Block D, 1st floor", "Ophthalmologist", "FCPS (Eye)",
     ["Blurred vision", "Eye check-up", "Cataract review", "Red eye"]),
    ("General Medicine", "MED", "Block A, Ground floor", "Internal Medicine Specialist", "FCPS (Medicine)",
     ["Fever", "Diabetes review", "General check-up", "Stomach pain"]),
    ("Emergency", "ER", "Ground floor, East wing", "Emergency Physician", "MCEM",
     ["Accident injury", "Severe abdominal pain", "Breathing difficulty", "High fever"]),
]

MALE = ["Arif", "Tanvir", "Mahmud", "Rakib", "Sajid", "Imran", "Farhan", "Nayeem", "Zahid", "Rafiq",
        "Kamal", "Shakil", "Habib", "Jubayer", "Mizanur", "Asif", "Nasir", "Fahim", "Rashed", "Sohel"]
FEMALE = ["Nusrat", "Farzana", "Sadia", "Tahmina", "Shirin", "Rumana", "Nadia", "Laila", "Sharmin", "Mehjabin",
          "Afsana", "Sumaiya", "Tasnim", "Jannat", "Rokeya", "Anika", "Sabina", "Mithila", "Nasrin", "Lubna"]
LAST = ["Rahman", "Hossain", "Ahmed", "Chowdhury", "Islam", "Khan", "Uddin", "Akter", "Sarker", "Haque",
        "Karim", "Miah", "Begum", "Siddique", "Alam", "Talukder", "Bhuiyan", "Mollah", "Kabir", "Sultana"]
CITIES = ["Dhaka", "Dhaka", "Dhaka", "Gazipur", "Narayanganj", "Chattogram", "Sylhet", "Khulna", "Rajshahi", "Cumilla"]
AREAS = ["Dhanmondi", "Mirpur", "Uttara", "Mohammadpur", "Banani", "Bashundhara", "Motijheel", "Old Dhaka", "Badda"]
BLOOD = ["O+"] * 30 + ["B+"] * 28 + ["A+"] * 22 + ["AB+"] * 8 + ["O-", "B-", "A-", "AB-"] * 3
ALLERGIES = ["Penicillin", "Sulfa drugs", "Peanuts", "Dust and pollen", "Seafood", "Aspirin"]
WEEK = ["sat", "sun", "mon", "tue", "wed", "thu", "fri"]

SHIFTS = {"morning": (time(9), time(14)), "evening": (time(16), time(21)), "er": (time(8), time(20))}


def phone():
    return f"+880 1{random.choice('3456789')}{random.randint(10000000, 99999999)}"


def slots(start, end, minutes=20):
    cursor = datetime.combine(date.today(), start)
    stop = datetime.combine(date.today(), end)
    while cursor < stop:
        yield cursor.time()
        cursor += timedelta(minutes=minutes)


class Command(BaseCommand):
    help = "Create demo departments, doctors, patients and appointments (local development only)."

    def add_arguments(self, parser):
        parser.add_argument("--patients", type=int, default=90)
        parser.add_argument("--days-back", type=int, default=150)

    def handle(self, *args, **opts):
        if Department.objects.exists():
            self.stdout.write("Hospital data already exists; nothing to seed.")
            return

        today = timezone.localdate()
        now_time = timezone.localtime().time()
        admin = User.objects.filter(is_superuser=True).order_by("id").first()
        used_names = set()

        def person(gender):
            while True:
                first = random.choice(MALE if gender == "male" else FEMALE)
                last = random.choice(LAST)
                if (first, last) not in used_names:
                    used_names.add((first, last))
                    return first, last

        # Departments and doctors -------------------------------------------------
        doctors = []
        for name, code, location, specialization, degree, _ in DEPARTMENTS:
            dept = Department.objects.create(
                name=name, code=code, location=location, phone=f"+880 2 55{random.randint(100000, 999999)}",
                description=f"{name} outpatient and inpatient services.",
            )
            for i in range(2):
                gender = random.choice(["male", "female"])
                first, last = person(gender)
                er = code == "ER"
                shift = "er" if er else ("morning" if i == 0 else "evening")
                days = WEEK if er else sorted(random.sample(WEEK[:6], random.randint(4, 6)), key=WEEK.index)
                doctor = Doctor.objects.create(
                    first_name=first, last_name=last, gender=gender, department=dept,
                    email=f"{first.lower()}.{last.lower()}@hospital.example.org", phone=phone(),
                    specialization=specialization, qualification=f"MBBS, {degree}",
                    registration_no=f"A-{random.randint(20000, 99999)}",
                    experience_years=random.randint(4, 28), consultation_fee=random.choice(range(500, 1600, 100)),
                    available_days=days, shift_start=SHIFTS[shift][0], shift_end=SHIFTS[shift][1],
                    joined_on=today - timedelta(days=random.randint(200, 3000)),
                    bio=f"{specialization} with a focus on patient-centred care.",
                )
                doctors.append((doctor, dept))
            dept.head = doctors[-2][0]
            dept.save(update_fields=["head"])
        reasons = {code: r for _, code, _, _, _, r in DEPARTMENTS}
        self.stdout.write(self.style.SUCCESS(f"Departments: {len(DEPARTMENTS)}, doctors: {len(doctors)}"))

        # Patients -----------------------------------------------------------------
        patients = []
        for _ in range(opts["patients"]):
            gender = random.choice(["male", "female"])
            first, last = person(gender)
            city = random.choice(CITIES)
            patient = Patient.objects.create(
                first_name=first, last_name=last, gender=gender,
                date_of_birth=today - timedelta(days=random.randint(365, 85 * 365)),
                blood_group=random.choice(BLOOD), phone=phone(),
                email=f"{first.lower()}.{last.lower()}{random.randint(1, 99)}@example.com" if random.random() > 0.3 else "",
                address=f"House {random.randint(1, 120)}, Road {random.randint(1, 30)}, "
                        f"{random.choice(AREAS) if city == 'Dhaka' else city + ' Sadar'}",
                city=city,
                emergency_contact_name=f"{random.choice(MALE + FEMALE)} {last}", emergency_contact_phone=phone(),
                allergies=random.choice(ALLERGIES) if random.random() < 0.2 else "",
            )
            joined = today - timedelta(days=random.randint(0, opts["days_back"] + 30))
            Patient.objects.filter(pk=patient.pk).update(
                created_at=timezone.make_aware(datetime.combine(joined, time(random.randint(8, 19), random.randint(0, 59))))
            )
            patient.joined = joined
            patients.append(patient)
        self.stdout.write(self.style.SUCCESS(f"Patients: {len(patients)}"))

        # Appointments -------------------------------------------------------------
        types = ["consultation"] * 55 + ["follow_up"] * 25 + ["checkup"] * 15 + ["emergency"] * 5
        booked = set()
        appointments = []
        for offset in range(-opts["days_back"], 15):
            day = today + timedelta(days=offset)
            working = [(d, dept) for d, dept in doctors if d.works_on(day)]
            per_day = random.randint(12, 18) if offset == 0 else random.randint(5, 11)
            for _ in range(per_day):
                doctor, dept = random.choice(working)
                free = [t for t in slots(doctor.shift_start, doctor.shift_end) if (doctor.pk, day, t) not in booked]
                if not free:
                    continue
                slot = random.choice(free)
                booked.add((doctor.pk, day, slot))
                eligible = [p for p in patients if p.joined <= day] or patients
                if offset < 0 or (offset == 0 and slot < now_time):
                    status = random.choices(["completed", "cancelled", "no_show"], [82, 10, 8])[0]
                else:
                    status = "cancelled" if random.random() < 0.05 else "scheduled"
                appointments.append(Appointment(
                    patient=random.choice(eligible), doctor=doctor, date=day, time=slot,
                    type="emergency" if dept.code == "ER" else random.choice(types),
                    reason=random.choice(reasons[dept.code]), status=status,
                    fee=doctor.consultation_fee, created_by=admin,
                ))
        Appointment.objects.bulk_create(appointments, batch_size=500)
        self.stdout.write(self.style.SUCCESS(f"Appointments: {len(appointments)}"))
