import hashlib
from datetime import time, timedelta
from decimal import Decimal
from unittest import mock

from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.models import Role, User
from admissions import services as adm_services
from admissions.models import Bed, Ward
from hms.models import Appointment, Doctor, Patient

from .models import Invoice, InvoiceItem, Payment, ServiceCharge, TaxRate


def staff(email, role):
    return User.objects.create_user(email=email, password="Str0ng-pass!", full_name=email.split("@")[0],
                                    is_staff=True, role=Role.objects.get(code=role))


def D(v):
    return Decimal(str(v))


class BillingTests(APITestCase):
    def setUp(self):
        self.accountant = staff("acc@example.com", "accountant")
        self.reception = staff("desk@example.com", "receptionist")
        self.doctor = Doctor.objects.create(first_name="Nadia", consultation_fee=800)
        self.patient = Patient.objects.create(first_name="Rahim", phone="01711000000")
        self.visit = Appointment.objects.create(patient=self.patient, doctor=self.doctor, date=timezone.localdate() - timedelta(days=1),
                                                time=time(10), status="completed", fee=800)
        self.ecg = ServiceCharge.objects.create(code="ECG", name="ECG", category="procedure", price=500, taxable=True)
        self.vat = TaxRate.objects.create(name="VAT 10%", percent=10)
        self.client.force_authenticate(self.accountant)

    def create(self, **body):
        return self.client.post("/api/invoices/", {"patient": self.patient.pk, **body}, format="json")

    def test_unbilled_visit_billed_once_and_freed_on_cancel(self):
        unbilled = self.client.get(f"/api/invoices/unbilled/?patient={self.patient.pk}").data
        self.assertEqual([u["source_type"] for u in unbilled], ["appointment"])
        res = self.create(sources=[{"source_type": "appointment", "source_id": self.visit.pk}])
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(D(res.data["total"]), D(800))
        self.assertEqual(self.client.get(f"/api/invoices/unbilled/?patient={self.patient.pk}").data, [])
        again = self.create(sources=[{"source_type": "appointment", "source_id": self.visit.pk}])
        self.assertEqual(again.status_code, 400)
        self.client.post(f"/api/invoices/{res.data['id']}/cancel/", {"reason": "Wrong patient"}, format="json")
        self.assertEqual(self.create(sources=[{"source_type": "appointment", "source_id": self.visit.pk}]).status_code, 201)

    def test_totals_discount_and_tax_are_computed_on_server(self):
        res = self.create(sources=[{"source_type": "appointment", "source_id": self.visit.pk}],
                          items=[{"service": self.ecg.pk, "quantity": 2},
                                 {"description": "Dressing", "unit_price": "300", "quantity": 1, "total": "1"}])
        inv = res.data["id"]
        self.client.post(f"/api/invoices/{inv}/tax/", {"tax_rate": self.vat.pk}, format="json")
        res = self.client.post(f"/api/invoices/{inv}/discount/", {"discount_type": "percent", "discount_value": "10",
                                                                   "discount_reason": "Senior citizen"}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        # subtotal 800 + 1000 + 300 = 2100; discount 10% = 210; taxable ECG 1000 less its share of discount (100) = 900 → VAT 90
        self.assertEqual(D(res.data["subtotal"]), D("2100.00"))
        self.assertEqual(D(res.data["discount_amount"]), D("210.00"))
        self.assertEqual(D(res.data["tax_amount"]), D("90.00"))
        self.assertEqual(D(res.data["total"]), D("1980.00"))

    def test_discount_needs_permission(self):
        inv = self.create(items=[{"service": self.ecg.pk}]).data["id"]
        self.client.force_authenticate(self.reception)
        res = self.client.post(f"/api/invoices/{inv}/discount/", {"discount_type": "amount", "discount_value": "100",
                                                                   "discount_reason": "x"}, format="json")
        self.assertEqual(res.status_code, 403)

    def test_partial_and_full_payment_rules(self):
        inv = self.create(sources=[{"source_type": "appointment", "source_id": self.visit.pk}], issue=True).data["id"]
        self.client.force_authenticate(self.reception)
        res = self.client.post(f"/api/invoices/{inv}/pay/", {"amount": "300", "method": "cash"}, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["status"], "partially_paid")
        self.assertEqual(D(res.data["balance"]), D(500))
        # Locked once money is taken.
        self.client.force_authenticate(self.accountant)
        self.assertEqual(self.client.post(f"/api/invoices/{inv}/add_items/", {"items": [{"service": self.ecg.pk}]}, format="json").status_code, 400)
        self.client.force_authenticate(self.reception)
        self.assertEqual(self.client.post(f"/api/invoices/{inv}/pay/", {"amount": "600", "method": "cash"}, format="json").status_code, 400)
        bad = self.client.post(f"/api/invoices/{inv}/pay/", {"amount": "500", "method": "bkash", "reference": "x"}, format="json")
        self.assertEqual(bad.status_code, 400)
        card = self.client.post(f"/api/invoices/{inv}/pay/", {"amount": "100", "method": "card", "reference": "4111111111111111"}, format="json")
        self.assertEqual(card.status_code, 400)
        res = self.client.post(f"/api/invoices/{inv}/pay/", {"amount": "500", "method": "bkash", "reference": "9gh4k2l1pq"}, format="json")
        self.assertEqual(res.data["status"], "paid")
        self.assertEqual(Payment.objects.get(method="bkash").reference, "9GH4K2L1PQ")
        # Same bKash transaction can't be used twice.
        inv2 = Invoice.objects.create(patient=self.patient, status="issued", total=100)
        dup = self.client.post(f"/api/invoices/{inv2.pk}/pay/", {"amount": "100", "method": "bkash", "reference": "9GH4K2L1PQ"}, format="json")
        self.assertEqual(dup.status_code, 400)

    def test_refund_rules_and_cancel_after_refund(self):
        inv = self.create(sources=[{"source_type": "appointment", "source_id": self.visit.pk}], issue=True).data["id"]
        self.client.post(f"/api/invoices/{inv}/pay/", {"amount": "800", "method": "cash"}, format="json")
        payment = Payment.objects.get(invoice_id=inv)
        self.assertEqual(self.client.post(f"/api/invoices/{inv}/cancel/", {"reason": "x"}, format="json").status_code, 400)
        self.client.force_authenticate(self.reception)
        self.assertEqual(self.client.post(f"/api/payments/{payment.pk}/refund/", {"amount": "100", "reason": "x"}, format="json").status_code, 403)
        self.client.force_authenticate(self.accountant)
        self.assertEqual(self.client.post(f"/api/payments/{payment.pk}/refund/", {"amount": "900", "reason": "too much"}, format="json").status_code, 400)
        res = self.client.post(f"/api/payments/{payment.pk}/refund/", {"amount": "800", "reason": "Visit not done"}, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(Invoice.objects.get(pk=inv).status, "refunded")
        self.assertEqual(self.client.post(f"/api/invoices/{inv}/cancel/", {"reason": "Refunded"}, format="json").status_code, 200)

    def test_admission_billed_after_discharge(self):
        ward = Ward.objects.create(name="General", daily_rate=1000)
        bed = Bed.objects.create(ward=ward, number="1")
        adm = adm_services.admit(patient=self.patient, doctor=self.doctor, bed_id=bed.pk, user=None, reason="Fever",
                                 admitted_at=timezone.now() - timedelta(days=2))
        adm.bed_assignments.update(started_at=timezone.now() - timedelta(days=2))
        self.assertEqual(self.create(sources=[{"source_type": "admission", "source_id": adm.pk}]).status_code, 400)
        adm_services.discharge(adm, user=None, discharge_type="recovered")
        res = self.create(sources=[{"source_type": "admission", "source_id": adm.pk}])
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(D(res.data["total"]), D(2000))
        self.assertEqual(res.data["admission"], adm.pk)


@override_settings(SSLCOMMERZ_STORE_ID="teststore", SSLCOMMERZ_STORE_PASSWORD="secret", FRONTEND_URL="http://front.test")
class SSLCommerzTests(APITestCase):
    def setUp(self):
        self.accountant = staff("acc@example.com", "accountant")
        self.patient = Patient.objects.create(first_name="Rahim")
        self.invoice = Invoice.objects.create(patient=self.patient, status="issued")
        InvoiceItem.objects.create(invoice=self.invoice, description="Ultrasound", unit_price=1500)
        self.invoice.recalculate()
        self.client.force_authenticate(self.accountant)

    def start(self):
        with mock.patch("billing.gateways.sslcommerz._post", return_value={"status": "SUCCESS", "GatewayPageURL": "https://pay.test/x"}):
            return self.client.post(f"/api/invoices/{self.invoice.pk}/pay_online/", {}, format="json")

    def signed(self, data):
        keys = ["amount", "currency", "status", "tran_id", "val_id"]
        fields = {k: data[k] for k in keys} | {"store_passwd": hashlib.md5(b"secret").hexdigest()}
        sign = hashlib.md5("&".join(f"{k}={fields[k]}" for k in sorted(fields)).encode()).hexdigest()
        return {**data, "verify_key": ",".join(keys), "verify_sign": sign}

    @override_settings(SSLCOMMERZ_STORE_ID="")
    def test_not_configured(self):
        self.assertEqual(self.client.post(f"/api/invoices/{self.invoice.pk}/pay_online/", {}, format="json").status_code, 503)

    def test_ipn_validates_with_gateway_before_marking_paid(self):
        res = self.start()
        self.assertEqual(res.status_code, 200, res.data)
        tran = res.data["tran_id"]
        payload = {"tran_id": tran, "val_id": "V1", "amount": "1500.00", "currency": "BDT", "status": "VALID"}
        self.client.force_authenticate(None)
        # Forged signature: refused.
        self.assertEqual(self.client.post("/api/payments/sslcommerz/ipn/", {**payload, "verify_key": "amount", "verify_sign": "bad"}).status_code, 400)
        # Gateway says amount differs: payment fails, invoice stays unpaid.
        with mock.patch("billing.gateways.sslcommerz._get", return_value={"status": "VALID", "tran_id": tran, "amount": "15.00", "currency": "BDT"}):
            self.client.post("/api/payments/sslcommerz/ipn/", self.signed(payload))
        self.assertEqual(Payment.objects.get(gateway_tran_id=tran).status, "failed")
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, "issued")

    def test_success_return_marks_invoice_paid_once(self):
        tran = self.start().data["tran_id"]
        valid = {"status": "VALID", "tran_id": tran, "amount": "1500.00", "currency": "BDT", "val_id": "V9", "card_type": "BKASH-BKash", "bank_tran_id": "B1"}
        self.client.force_authenticate(None)
        with mock.patch("billing.gateways.sslcommerz._get", return_value=valid):
            res = self.client.post("/api/payments/sslcommerz/return/success/", {"tran_id": tran, "val_id": "V9"})
            self.client.post("/api/payments/sslcommerz/ipn/", self.signed({"tran_id": tran, "val_id": "V9", "amount": "1500.00", "currency": "BDT", "status": "VALID"}))
        self.assertEqual(res.status_code, 302)
        self.assertEqual(res["Location"], f"http://front.test/billing/{self.invoice.pk}?payment=success")
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, "paid")
        self.assertEqual(self.invoice.amount_paid, Decimal("1500.00"))  # applied once despite two callbacks
