from rest_framework.test import APITestCase

from accounts.models import User

from .models import Hospital, HospitalRequest


class HospitalAdminApiTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            email="admin@example.test",
            password="test-password",
            full_name="Hospital Admin",
        )
        self.requester = User.objects.create_user(
            email="manager@example.test",
            full_name="Hospital Manager",
        )
        self.other_requester = User.objects.create_user(
            email="another-manager@example.test",
            full_name="Another Manager",
        )
        self.client.force_authenticate(self.admin)

    def test_create_hospital_with_facility_details(self):
        response = self.client.post(
            "/api/hospitals/",
            {
                "name": "Northstar Hospital",
                "hospital_type": Hospital.Type.GENERAL,
                "services": ["Emergency care", "Imaging"],
                "specialties": ["Cardiology"],
                "emergency_available": True,
                "bed_capacity": 180,
                "operating_hours": "24/7",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        hospital = Hospital.objects.get(pk=response.data["id"])
        self.assertEqual(hospital.services, ["Emergency care", "Imaging"])
        self.assertEqual(hospital.specialties, ["Cardiology"])
        self.assertTrue(hospital.emergency_available)
        self.assertEqual(hospital.bed_capacity, 180)

    def test_negative_bed_capacity_is_rejected(self):
        response = self.client.post(
            "/api/hospitals/",
            {"name": "Invalid Hospital", "bed_capacity": -1},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("bed_capacity", response.data)

    def test_approving_new_hospital_request_assigns_manager_and_closes_other_requests(self):
        hospital = Hospital.objects.create(name="Cedar Grove Hospital", is_active=False)
        request = HospitalRequest.objects.create(
            hospital=hospital,
            user=self.requester,
            first_name="Hospital",
            last_name="Manager",
            type=HospitalRequest.Type.NEW_HOSPITAL,
        )
        competing_request = HospitalRequest.objects.create(
            hospital=hospital,
            user=self.other_requester,
            first_name="Another",
            last_name="Manager",
        )

        response = self.client.post(
            f"/api/hospital-requests/{request.pk}/approve/",
            {"note": "Verified"},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        hospital.refresh_from_db()
        request.refresh_from_db()
        competing_request.refresh_from_db()
        self.assertEqual(hospital.manager, self.requester)
        self.assertTrue(hospital.is_active)
        self.assertEqual(request.status, HospitalRequest.Status.APPROVED)
        self.assertEqual(competing_request.status, HospitalRequest.Status.REJECTED)
