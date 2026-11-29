from datetime import time, timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.models import Role, User
from audit.models import AuditLog
from notifications.models import Notification

from .models import WEEKDAY_BY_INDEX, Appointment, Doctor, DoctorLeave, DoctorSchedule, Patient, PatientAllergy, PatientDocument


def staff(email, role):
    return User.objects.create_user(email=email, password="Str0ng-pass!", full_name=email.split("@")[0],
                                    is_staff=True, role=Role.objects.get(code=role))


def next_weekday(index):
    """The next date (after today) that falls on Python weekday `index` (Mon=0)."""
    day = timezone.localdate() + timedelta(days=1)
    while day.weekday() != index:
        day += timedelta(days=1)
    return day


@override_settings(PRIVATE_MEDIA_ROOT="/tmp/hms-test-private-media")
class ClinicalTests(APITestCase):
    def setUp(self):
        self.admin = staff("admin@example.com", "hospital_admin")
        self.doctor_user = staff("doc@example.com", "doctor")
        self.receptionist = staff("desk@example.com", "receptionist")
        self.doctor = Doctor.objects.create(first_name="Nadia", last_name="Rahman", consultation_fee=700, user=self.doctor_user)
        self.monday = next_weekday(0)
        DoctorSchedule.objects.create(doctor=self.doctor, weekday=WEEKDAY_BY_INDEX[0], start_time=time(9), end_time=time(12),
                                      slot_minutes=20, max_patients=3)
        self.doctor.sync_legacy_schedule()
        self.patient = Patient.objects.create(first_name="Rahim", last_name="Uddin", email="rahim@example.com")
        self.client.force_authenticate(self.admin)

    def book(self, t="09:00", day=None, patient=None):
        return self.client.post("/api/appointments/", {
            "patient": (patient or self.patient).pk, "doctor": self.doctor.pk,
            "date": (day or self.monday).isoformat(), "time": t,
        }, format="json")

    # ---- booking rules -------------------------------------------------------------------------------------
    def test_double_booking_refused_by_api_and_database(self):
        self.assertEqual(self.book().status_code, 201)
        res = self.book()
        self.assertEqual(res.status_code, 400)
        self.assertIn("time", res.data)
        # Even bypassing the API, the database refuses a second scheduled appointment in the same slot.
        with self.assertRaises(IntegrityError), transaction.atomic():
            Appointment.objects.create(patient=self.patient, doctor=self.doctor, date=self.monday, time=time(9))

    def test_fee_defaults_to_doctor_fee_and_doctor_is_notified(self):
        with self.captureOnCommitCallbacks(execute=True):
            res = self.book()
        self.assertEqual(res.status_code, 201)
        self.assertEqual(float(res.data["fee"]), 700.0)
        self.assertTrue(Notification.objects.filter(recipient=self.doctor_user, title__startswith="New appointment").exists())

    def test_hours_leave_and_daily_limit(self):
        self.assertEqual(self.book("14:00").status_code, 400)          # outside Monday hours
        self.assertEqual(self.book(day=next_weekday(1)).status_code, 400)  # does not work Tuesdays
        for t in ("09:00", "09:20", "09:40"):
            self.assertEqual(self.book(t, patient=Patient.objects.create(first_name=t)).status_code, 201)
        self.assertEqual(self.book("10:00").status_code, 400)          # max 3 patients that day
        DoctorLeave.objects.create(doctor=self.doctor, start_date=self.monday + timedelta(days=7), end_date=self.monday + timedelta(days=7))
        self.assertEqual(self.book(day=self.monday + timedelta(days=7)).status_code, 400)

    def test_reschedule_and_cancel(self):
        first = self.book().data["id"]
        self.book("09:20", patient=Patient.objects.create(first_name="Other"))
        # Into a taken slot -> refused; into a free one -> moved and counted.
        res = self.client.post(f"/api/appointments/{first}/reschedule/", {"date": self.monday.isoformat(), "time": "09:20"}, format="json")
        self.assertEqual(res.status_code, 400)
        res = self.client.post(f"/api/appointments/{first}/reschedule/", {"date": self.monday.isoformat(), "time": "10:00",
                                                                          "reason": "Doctor running late"}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["reschedule_count"], 1)
        # A doctor may not cancel; reception may, with a reason.
        self.client.force_authenticate(self.doctor_user)
        self.assertEqual(self.client.post(f"/api/appointments/{first}/cancel/", {}, format="json").status_code, 403)
        self.client.force_authenticate(self.receptionist)
        res = self.client.post(f"/api/appointments/{first}/cancel/", {"reason": "Patient travelling"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["status"], "cancelled")
        self.assertEqual(res.data["cancel_reason"], "Patient travelling")

    def test_calendar_and_availability(self):
        self.book()
        res = self.client.get(f"/api/appointments/calendar/?start={self.monday}&end={self.monday + timedelta(days=6)}")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["days"][0]["total"], 1)
        res = self.client.get(f"/api/doctors/{self.doctor.pk}/availability/?date={self.monday}")
        self.assertEqual(res.data["slot_minutes"], 20)
        self.assertFalse(next(s for s in res.data["slots"] if s["time"] == "09:00")["available"])

    # ---- patients ----------------------------------------------------------------------------------------------
    def test_medical_details_hidden_without_permission(self):
        PatientAllergy.objects.create(patient=self.patient, allergen="Penicillin")
        self.client.force_authenticate(self.receptionist)
        data = self.client.get(f"/api/patients/{self.patient.pk}/").data
        self.assertNotIn("allergy_list", data)
        self.assertNotIn("medical_notes", data)
        self.assertEqual(self.client.get(f"/api/patient-allergies/?patient={self.patient.pk}").status_code, 403)
        self.client.force_authenticate(self.doctor_user)
        self.assertEqual(self.client.get(f"/api/patients/{self.patient.pk}/").data["allergy_list"], ["Penicillin"])

    def test_document_upload_checks_content_and_download_is_audited(self):
        fake = SimpleUploadedFile("scan.pdf", b"this is not a pdf", content_type="application/pdf")
        res = self.client.post("/api/patient-documents/", {"patient": self.patient.pk, "title": "Scan", "file": fake}, format="multipart")
        self.assertEqual(res.status_code, 400)
        pdf = SimpleUploadedFile("scan.pdf", b"%PDF-1.4\n%test\n", content_type="application/pdf")
        res = self.client.post("/api/patient-documents/", {"patient": self.patient.pk, "title": "CBC report", "category": "report",
                                                           "file": pdf}, format="multipart")
        self.assertEqual(res.status_code, 201, res.data)
        doc = PatientDocument.objects.get()
        self.assertNotIn(self.patient.full_name, doc.file.name)  # random file name
        self.client.force_authenticate(self.receptionist)
        self.assertEqual(self.client.get(f"/api/patient-documents/{doc.pk}/download/").status_code, 403)
        self.client.force_authenticate(self.doctor_user)
        res = self.client.get(f"/api/patient-documents/{doc.pk}/download/")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(b"".join(res.streaming_content)[:5], b"%PDF-")
        self.assertTrue(AuditLog.objects.filter(action="download", object_id=str(doc.pk)).exists())

    def test_archive_and_restore_patient(self):
        res = self.client.delete(f"/api/patients/{self.patient.pk}/")
        self.assertEqual(res.status_code, 204)
        self.assertFalse(Patient.objects.filter(pk=self.patient.pk).exists())
        self.assertTrue(Patient.all_objects.filter(pk=self.patient.pk, deleted_at__isnull=False).exists())
        self.assertEqual(self.client.get("/api/patients/?archived=1").data["count"], 1)
        self.assertEqual(self.client.post(f"/api/patients/{self.patient.pk}/restore/").status_code, 200)
        self.assertTrue(Patient.objects.filter(pk=self.patient.pk).exists())

    def test_cannot_archive_patient_with_upcoming_appointment(self):
        self.book()
        self.assertEqual(self.client.delete(f"/api/patients/{self.patient.pk}/").status_code, 400)

    def test_doctor_schedule_saved_through_api_updates_legacy_fields(self):
        res = self.client.patch(f"/api/doctors/{self.doctor.pk}/", {"schedules": [
            {"weekday": "sun", "start_time": "10:00", "end_time": "13:00", "slot_minutes": 15},
            {"weekday": "wed", "start_time": "16:00", "end_time": "20:00"},
        ]}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.doctor.refresh_from_db()
        self.assertEqual(self.doctor.available_days, ["sun", "wed"])
        self.assertEqual(self.doctor.shift_start, time(10))
        self.assertEqual(self.doctor.shift_end, time(20))

    def test_performance_and_department_analytics(self):
        Appointment.objects.create(patient=self.patient, doctor=self.doctor, date=timezone.localdate() - timedelta(days=2),
                                   time=time(9), status="completed", fee=700)
        res = self.client.get(f"/api/doctors/{self.doctor.pk}/performance/?period=30d")
        self.assertEqual(res.data["completed"], 1)
        self.assertEqual(res.data["revenue"], 700.0)
        self.assertEqual(self.client.get("/api/departments/analytics/?period=30d").status_code, 200)
