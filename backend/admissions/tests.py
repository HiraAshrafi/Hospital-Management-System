from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.models import Role, User
from hms.models import Doctor, Patient

from . import services
from .models import Admission, Bed, BedAssignment, Ward


def staff(email, role):
    return User.objects.create_user(email=email, password="Str0ng-pass!", full_name=email.split("@")[0],
                                    is_staff=True, role=Role.objects.get(code=role))


class AdmissionTests(APITestCase):
    def setUp(self):
        self.nurse = staff("nurse@example.com", "nurse")
        self.accountant = staff("acc@example.com", "accountant")
        self.doctor = Doctor.objects.create(first_name="Kamal", last_name="Hossain")
        self.general = Ward.objects.create(name="General Male", ward_type="general", gender="male", daily_rate=800)
        self.icu = Ward.objects.create(name="ICU", ward_type="icu", daily_rate=6000)
        self.bed1 = Bed.objects.create(ward=self.general, number="01")
        self.bed2 = Bed.objects.create(ward=self.general, number="02")
        self.icu_bed = Bed.objects.create(ward=self.icu, number="I1", bed_type="icu")
        self.patient = Patient.objects.create(first_name="Rahim", gender="male")
        self.other = Patient.objects.create(first_name="Karim", gender="male")
        self.client.force_authenticate(self.nurse)

    def admit(self, patient=None, bed=None, **extra):
        return self.client.post("/api/admissions/", {
            "patient": (patient or self.patient).pk, "doctor": self.doctor.pk, "bed": (bed or self.bed1).pk,
            "reason": "Fever", **extra,
        }, format="json")

    def test_one_patient_per_bed_and_one_admission_per_patient(self):
        res = self.admit()
        self.assertEqual(res.status_code, 201, res.data)
        self.assertTrue(res.data["admission_no"].startswith("ADM"))
        self.bed1.refresh_from_db()
        self.assertEqual(self.bed1.status, Bed.Status.OCCUPIED)
        self.assertEqual(self.admit(patient=self.other).status_code, 400)       # bed taken
        self.assertEqual(self.admit(bed=self.bed2).status_code, 400)            # patient already admitted
        # Database guard, even bypassing the service layer.
        other_adm = Admission.objects.create(patient=self.other, doctor=self.doctor, reason="x")
        with self.assertRaises(IntegrityError), transaction.atomic():
            BedAssignment.objects.create(admission=other_adm, bed=self.bed1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Admission.objects.create(patient=self.patient, doctor=self.doctor, reason="again")

    def test_ward_gender_rule(self):
        woman = Patient.objects.create(first_name="Rina", gender="female")
        res = self.admit(patient=woman)
        self.assertEqual(res.status_code, 400)
        self.assertIn("male", str(res.data["bed"]).lower())

    def test_transfer_to_icu_frees_old_bed(self):
        adm = self.admit().data["id"]
        res = self.client.post(f"/api/admissions/{adm}/transfer/", {"bed": self.icu_bed.pk, "notes": "Low SpO2"}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertTrue(res.data["is_icu"])
        self.bed1.refresh_from_db()
        self.icu_bed.refresh_from_db()
        self.assertEqual(self.bed1.status, Bed.Status.CLEANING)
        self.assertEqual(self.icu_bed.status, Bed.Status.OCCUPIED)
        stays = BedAssignment.objects.filter(admission_id=adm).order_by("started_at")
        self.assertEqual([s.reason for s in stays], ["admission", "icu_step_up"])
        # Occupied beds can't be set to available by hand; cleaning ones can.
        self.assertEqual(self.client.post(f"/api/beds/{self.icu_bed.pk}/set_status/", {"status": "available"}, format="json").status_code, 400)
        self.assertEqual(self.client.post(f"/api/beds/{self.bed1.pk}/set_status/", {"status": "available"}, format="json").status_code, 200)

    def test_discharge_and_charges(self):
        three_days_ago = timezone.now() - timedelta(days=3)
        adm = services.admit(patient=self.patient, doctor=self.doctor, bed_id=self.bed1.pk, user=self.nurse,
                             reason="Pneumonia", admitted_at=three_days_ago)
        BedAssignment.objects.filter(admission=adm).update(started_at=three_days_ago)
        services.transfer(adm, bed_id=self.icu_bed.pk, user=self.nurse, when=three_days_ago + timedelta(days=1))
        res = self.client.post(f"/api/admissions/{adm.pk}/discharge/", {
            "discharge_type": "recovered", "discharge_summary": "Treated with antibiotics", "follow_up_date": (timezone.localdate() + timedelta(days=7)).isoformat(),
        }, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["status"], "discharged")
        self.icu_bed.refresh_from_db()
        self.assertEqual(self.icu_bed.status, Bed.Status.CLEANING)
        charges = self.client.get(f"/api/admissions/{adm.pk}/charges/").data
        # 1 night general (800) + 2 nights ICU (6000): the move-day is billed once.
        self.assertEqual(charges["days"], 3)
        self.assertEqual(Decimal(str(charges["total"])), Decimal("12800"))

    def test_same_day_discharge_charges_one_day(self):
        adm = services.admit(patient=self.patient, doctor=self.doctor, bed_id=self.bed1.pk, user=self.nurse, reason="Day care")
        services.discharge(adm, user=self.nurse, discharge_type="recovered")
        self.assertEqual(services.bed_charges(adm)["total"], Decimal("800"))

    def test_emergency_admission_registers_new_patient(self):
        res = self.client.post("/api/admissions/", {
            "new_patient": {"first_name": "Unknown", "last_name": "Male", "gender": "male", "age_years": 40},
            "doctor": self.doctor.pk, "bed": self.icu_bed.pk, "admission_type": "emergency", "reason": "Road accident",
        }, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertTrue(res.data["patient_info"]["mrn"].startswith("PT"))
        self.assertEqual(res.data["type_label"], "Emergency")

    def test_cancel_frees_bed_and_patient_shows_admitted(self):
        adm = self.admit().data["id"]
        self.assertEqual(self.client.get(f"/api/patients/{self.patient.pk}/").data["status"], "admitted")
        res = self.client.post(f"/api/admissions/{adm}/cancel/", {"reason": "Wrong patient"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.bed1.refresh_from_db()
        self.assertEqual(self.bed1.status, Bed.Status.AVAILABLE)

    def test_permissions(self):
        self.client.force_authenticate(self.accountant)
        self.assertEqual(self.client.get("/api/admissions/").status_code, 403)
        self.assertEqual(self.admit().status_code, 403)
        self.client.force_authenticate(self.nurse)
        self.assertEqual(self.client.post("/api/wards/", {"name": "New ward"}, format="json").status_code, 403)  # wards.manage

    def test_board_and_stats(self):
        self.admit()
        board = self.client.get("/api/beds/board/").data
        general = next(w for w in board if w["name"] == "General Male")
        bed = next(b for b in general["beds"] if b["number"] == "01")
        self.assertEqual(bed["occupant"]["patient_name"], "Rahim")
        stats = self.client.get("/api/admissions/stats/").data
        self.assertEqual(stats["admitted"], 1)
        self.assertEqual(stats["beds_total"], 3)
        self.assertEqual(stats["icu_total"], 1)
