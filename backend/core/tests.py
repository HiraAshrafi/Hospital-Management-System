from rest_framework.test import APITestCase

from accounts.models import Role, User
from audit.models import AuditLog, LoginHistory
from hms.models import Patient


def staff(email, role_code, **extra):
    return User.objects.create_user(email=email, password="Str0ng-pass!", full_name=email.split("@")[0],
                                    is_staff=True, role=Role.objects.get(code=role_code), **extra)


class RoleAccessTests(APITestCase):
    def setUp(self):
        self.receptionist = staff("reception@example.com", "receptionist")
        self.nurse = staff("nurse@example.com", "nurse")
        self.patient = Patient.objects.create(first_name="Rahim", last_name="Uddin", allergies="Penicillin")

    def test_receptionist_can_list_and_register_but_not_archive_patients(self):
        self.client.force_authenticate(self.receptionist)
        self.assertEqual(self.client.get("/api/patients/").status_code, 200)
        res = self.client.post("/api/patients/", {"first_name": "Karim"}, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(self.client.delete(f"/api/patients/{self.patient.pk}/").status_code, 403)

    def test_nurse_cannot_manage_staff_or_see_audit_log(self):
        self.client.force_authenticate(self.nurse)
        self.assertEqual(self.client.get("/api/staff/").status_code, 403)
        self.assertEqual(self.client.get("/api/audit-logs/").status_code, 403)
        self.assertEqual(self.client.get("/api/hospitals/").status_code, 403)

    def test_inactive_role_grants_nothing(self):
        Role.objects.filter(code="receptionist").update(is_active=False)
        self.client.force_authenticate(User.objects.get(pk=self.receptionist.pk))
        self.assertEqual(self.client.get("/api/patients/").status_code, 403)

    def test_non_staff_app_user_is_refused(self):
        app_user = User.objects.create_user(email="app@example.com", password="Str0ng-pass!")
        self.client.force_authenticate(app_user)
        self.assertEqual(self.client.get("/api/patients/").status_code, 403)

    def test_me_returns_role_and_permissions(self):
        self.client.force_authenticate(self.nurse)
        data = self.client.get("/api/auth/me/").json()
        self.assertEqual(data["role"], "nurse")
        self.assertIn("admissions.manage", data["permissions"])
        self.assertNotIn("billing.refund", data["permissions"])

    def test_changes_are_audited(self):
        self.client.force_authenticate(self.receptionist)
        self.client.patch(f"/api/patients/{self.patient.pk}/", {"phone": "01711000000"}, format="json")
        log = AuditLog.objects.get(action="update", model="hms.patient")
        self.assertEqual(log.user, self.receptionist)
        self.assertEqual(log.changes["phone"], ["", "01711000000"])


class StaffRulesTests(APITestCase):
    def setUp(self):
        self.hr = staff("hr@example.com", "hr_manager")
        self.client.force_authenticate(self.hr)

    def test_hr_creates_staff_with_role_and_employee_id(self):
        res = self.client.post("/api/staff/", {
            "email": "New.Nurse@Example.com", "full_name": "New Nurse", "role": "nurse", "password": "Str0ng-pass!",
            "profile": {"designation": "Staff nurse"},
        }, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        user = User.objects.get(email="new.nurse@example.com")
        self.assertTrue(user.is_staff)
        self.assertTrue(user.staff_profile.employee_id.startswith("EMP"))

    def test_cannot_change_own_role_or_grant_super_admin(self):
        res = self.client.patch(f"/api/staff/{self.hr.pk}/", {"role": "hospital_admin"}, format="json")
        self.assertEqual(res.status_code, 400)
        res = self.client.post("/api/staff/", {"email": "x@example.com", "full_name": "X", "role": "super_admin",
                                               "password": "Str0ng-pass!"}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_hr_cannot_edit_role_permissions(self):
        role = Role.objects.get(code="nurse")
        res = self.client.patch(f"/api/roles/{role.pk}/", {"permissions": []}, format="json")
        self.assertEqual(res.status_code, 403)


class LoginHistoryTests(APITestCase):
    def test_failed_and_successful_admin_logins_are_recorded(self):
        staff("doc@example.com", "doctor")
        self.client.post("/api/auth/login/", {"email": "doc@example.com", "password": "wrong"}, format="json")
        res = self.client.post("/api/auth/login/", {"email": "doc@example.com", "password": "Str0ng-pass!"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(LoginHistory.objects.filter(email="doc@example.com", success=False).count(), 1)
        self.assertEqual(LoginHistory.objects.filter(email="doc@example.com", success=True).count(), 1)
        self.assertIn("permissions", res.json()["user"])
