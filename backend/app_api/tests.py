import re
from datetime import time, timedelta
from decimal import Decimal
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.models import User
from ambulances.models import Ambulance, AmbulanceTrip
from ambulances.services import record_location
from hms.models import Appointment, Department, Doctor
from hospitals.models import Hospital, HospitalRequest

API = "/api/app"
PASSWORD = "Str0ng-pass!"


class AppApiTestCase(APITestCase):
    def setUp(self):
        cache.clear()  # rate-limit counters live in the cache
        self.user = User.objects.create_user(email="rahim@example.com", password=PASSWORD, full_name="Rahim Uddin", phone="+8801711000000")
        dept = Department.objects.create(name="Cardiology")
        self.doctor = Doctor.objects.create(first_name="Nadia", last_name="Karim", department=dept, specialization="Cardiologist",
                                            consultation_fee=800, available_days=[], shift_start=time(9), shift_end=time(17))
        self.hospital = Hospital.objects.create(name="Northstar General Hospital", city="Dhaka", latitude=Decimal("23.746500"),
                                                longitude=Decimal("90.376000"), emergency_available=True)
        self.ambulance = Ambulance.objects.create(vehicle_no="DM-1", type="basic", driver_name="Abdul", driver_phone="+8801800000000",
                                                  base_fare=500, per_km_rate=40, min_fare=800)
        record_location(self.ambulance, 23.75, 90.38, 0)

    def login(self, user=None):
        res = self.client.post(f"{API}/auth/login/", {"email": (user or self.user).email, "password": PASSWORD}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {res.data['access']}")
        return res.data


class AuthTests(AppApiTestCase):
    def test_register_returns_tokens_and_rejects_duplicates(self):
        res = self.client.post(f"{API}/auth/register/", {"full_name": "Karim", "email": "Karim@Example.com", "password": PASSWORD}, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["user"]["email"], "karim@example.com")
        self.assertIn("access", res.data)
        again = self.client.post(f"{API}/auth/register/", {"full_name": "K", "email": "karim@example.com", "password": PASSWORD}, format="json")
        self.assertEqual(again.status_code, 400)
        self.assertIn("email", again.data)

    def test_register_rejects_weak_password(self):
        res = self.client.post(f"{API}/auth/register/", {"full_name": "K", "email": "k2@example.com", "password": "12345678"}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_login_and_wrong_password(self):
        self.assertIn("refresh", self.login())
        bad = self.client.post(f"{API}/auth/login/", {"email": self.user.email, "password": "nope"}, format="json")
        self.assertEqual(bad.status_code, 400)

    def test_me_requires_token_and_app_token_cannot_use_admin_api(self):
        self.assertEqual(self.client.get(f"{API}/me/").status_code, 401)
        self.login()
        self.assertEqual(self.client.get(f"{API}/me/").data["full_name"], "Rahim Uddin")
        self.assertEqual(self.client.get("/api/users/").status_code, 403)

    def test_refresh_and_logout(self):
        tokens = self.login()
        res = self.client.post(f"{API}/auth/refresh/", {"refresh": tokens["refresh"]}, format="json")
        self.assertEqual(res.status_code, 200)
        self.client.post(f"{API}/auth/logout/", {"refresh": res.data["refresh"]}, format="json")
        self.assertEqual(self.client.post(f"{API}/auth/refresh/", {"refresh": res.data["refresh"]}, format="json").status_code, 401)


class PasswordResetTests(AppApiTestCase):
    def test_unknown_email_gets_same_answer_and_no_mail(self):
        res = self.client.post(f"{API}/auth/forgot-password/", {"email": "nobody@example.com"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(mail.outbox), 0)

    def test_full_reset_flow(self):
        old_refresh = self.login()["refresh"]
        self.client.credentials()
        self.client.post(f"{API}/auth/forgot-password/", {"email": self.user.email}, format="json")
        self.assertEqual(len(mail.outbox), 1)
        code = re.search(r"\b(\d{6})\b", mail.outbox[0].body).group(1)

        wrong = "000000" if code != "000000" else "111111"
        res = self.client.post(f"{API}/auth/verify-reset-code/", {"email": self.user.email, "code": wrong}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("4 tries left", res.data["detail"])  # the failed attempt was counted

        res = self.client.post(f"{API}/auth/verify-reset-code/", {"email": self.user.email, "code": code}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        token = res.data["reset_token"]
        res = self.client.post(f"{API}/auth/reset-password/", {"reset_token": token, "new_password": "N3w-Str0ng-pass!"}, format="json")
        self.assertEqual(res.status_code, 200, res.data)

        self.assertEqual(self.client.post(f"{API}/auth/reset-password/", {"reset_token": token, "new_password": "An0ther-pass!"}, format="json").status_code, 400)
        self.assertEqual(self.client.post(f"{API}/auth/refresh/", {"refresh": old_refresh}, format="json").status_code, 401)  # other devices signed out
        ok = self.client.post(f"{API}/auth/login/", {"email": self.user.email, "password": "N3w-Str0ng-pass!"}, format="json")
        self.assertEqual(ok.status_code, 200)

    def test_code_dies_after_five_wrong_tries(self):
        self.client.post(f"{API}/auth/forgot-password/", {"email": self.user.email}, format="json")
        code = re.search(r"\b(\d{6})\b", mail.outbox[0].body).group(1)
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(5):
            self.client.post(f"{API}/auth/verify-reset-code/", {"email": self.user.email, "code": wrong}, format="json")
        res = self.client.post(f"{API}/auth/verify-reset-code/", {"email": self.user.email, "code": code}, format="json")
        self.assertEqual(res.status_code, 400)


class BookingTests(AppApiTestCase):
    def test_browse_without_login(self):
        self.assertEqual(self.client.get(f"{API}/doctors/").data["count"], 1)
        near = self.client.get(f"{API}/hospitals/", {"lat": 23.75, "lng": 90.38})
        self.assertIsNotNone(near.data["results"][0]["distance_km"])
        self.assertEqual(len(self.client.get(f"{API}/departments/").data), 1)

    def test_slots_book_double_book_and_cancel(self):
        day = (timezone.localdate() + timedelta(days=1)).isoformat()
        slots = self.client.get(f"{API}/doctors/{self.doctor.pk}/slots/", {"date": day}).data
        self.assertTrue(slots["works_this_day"])
        self.assertEqual(slots["slots"][0], {"time": "09:00", "available": True})

        self.login()
        res = self.client.post(f"{API}/appointments/", {"doctor": self.doctor.pk, "date": day, "time": "09:00", "reason": "Chest pain"}, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["fee"], "800.00")
        self.assertEqual(self.client.get(f"{API}/doctors/{self.doctor.pk}/slots/", {"date": day}).data["slots"][0]["available"], False)
        clash = self.client.post(f"{API}/appointments/", {"doctor": self.doctor.pk, "date": day, "time": "09:00"}, format="json")
        self.assertEqual(clash.status_code, 400)
        past = self.client.post(f"{API}/appointments/", {"doctor": self.doctor.pk, "date": "2020-01-01", "time": "10:00"}, format="json")
        self.assertEqual(past.status_code, 400)

        self.assertEqual(self.client.get(f"{API}/appointments/", {"when": "upcoming"}).data["count"], 1)
        cancel = self.client.post(f"{API}/appointments/{res.data['id']}/cancel/")
        self.assertEqual(cancel.data["status"], Appointment.Status.CANCELLED)
        self.assertEqual(self.client.get(f"{API}/me/patient/").data["first_name"], "Rahim")  # profile made on first booking


class HospitalRequestTests(AppApiTestCase):
    def test_claim_once_and_submit_new_hospital(self):
        self.login()
        res = self.client.post(f"{API}/hospitals/{self.hospital.pk}/claim/", {"first_name": "Rahim", "last_name": "Uddin"}, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(self.client.post(f"{API}/hospitals/{self.hospital.pk}/claim/", {"first_name": "Rahim"}, format="json").status_code, 400)

        new = self.client.post(f"{API}/hospitals/submit/", {"first_name": "Rahim", "name": "Green Life Clinic", "city": "Dhaka",
                                                            "website": "https://greenlife.example.org"}, format="json")
        self.assertEqual(new.status_code, 201, new.data)
        self.assertFalse(Hospital.objects.get(name="Green Life Clinic").is_active)  # hidden until approved
        self.assertEqual(HospitalRequest.objects.filter(user=self.user).count(), 2)
        self.assertEqual(self.client.get(f"{API}/hospital-requests/").data["count"], 2)


class AmbulanceTests(AppApiTestCase):
    @mock.patch("ambulances.pricing.is_night", return_value=False)  # fares below are day rates
    def test_quote_request_track_cancel(self, _is_night):
        quote = self.client.get(f"{API}/ambulance/quote/", {"pickup_lat": 23.7577, "pickup_lng": 90.3897, "hospital": self.hospital.pk}).data
        basic = next(o for o in quote["options"] if o["type"] == "basic")
        self.assertTrue(basic["available"])
        self.assertEqual(basic["fare"], 800.0)  # short trip → minimum fare

        self.login()
        body = {"pickup_lat": "23.757700", "pickup_lng": "90.389700", "destination_hospital": self.hospital.pk}
        res = self.client.post(f"{API}/ambulance/requests/", body, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["ambulance"]["vehicle_no"], "DM-1")
        self.assertEqual(res.data["contact_phone"], "+8801711000000")  # defaults to the account phone
        self.assertEqual(self.client.post(f"{API}/ambulance/requests/", body, format="json").status_code, 400)  # one at a time

        track = self.client.get(f"{API}/ambulance/requests/{res.data['id']}/").data
        self.assertEqual(track["status"], AmbulanceTrip.Status.DISPATCHED)
        self.assertIsNotNone(track["eta_minutes"])
        cancel = self.client.post(f"{API}/ambulance/requests/{res.data['id']}/cancel/")
        self.assertEqual(cancel.data["status"], AmbulanceTrip.Status.CANCELLED)
        self.ambulance.refresh_from_db()
        self.assertEqual(self.ambulance.status, Ambulance.Status.AVAILABLE)

    def test_no_free_ambulance(self):
        self.ambulance.status = Ambulance.Status.OFFLINE
        self.ambulance.save()
        self.login()
        res = self.client.post(f"{API}/ambulance/requests/", {"pickup_lat": "23.75", "pickup_lng": "90.38",
                                                              "destination_hospital": self.hospital.pk}, format="json")
        self.assertEqual(res.status_code, 409)
