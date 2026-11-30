"""
Billing rules. Views call these; every money change locks the invoice row and runs in one transaction.

Billable sources: other modules register a provider that lists a patient's unbilled items and can rebuild one
line from its id, so prices always come from the server's own records (never from the client).
"""
import re
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from core.permissions import has_perm_code

from .models import ZERO, Invoice, InvoiceItem, Payment, Refund, ServiceCharge, TaxRate, money

# --------------------------------------------------------------------------- billable sources
# source_type -> (list_unbilled(patient) -> [line dict], build_line(source_id, patient) -> line dict)
SOURCES = {}


def register_source(source_type, list_unbilled, build_line):
    SOURCES[source_type] = (list_unbilled, build_line)


def _billed_ids(source_type):
    return InvoiceItem.objects.filter(source_type=source_type, is_void=False).values_list("source_id", flat=True)


def _appointments_unbilled(patient):
    from hms.models import Appointment

    qs = (Appointment.objects.filter(patient=patient, status=Appointment.Status.COMPLETED, fee__gt=0)
          .exclude(pk__in=_billed_ids("appointment")).select_related("doctor").order_by("-date"))
    return [_appointment_line(a) for a in qs]


def _appointment_line(a):
    return {"source_type": "appointment", "source_id": a.pk, "category": ServiceCharge.Category.CONSULTATION,
            "description": f"Consultation · Dr. {a.doctor.full_name} · {a.date:%d %b %Y}", "quantity": Decimal("1"),
            "unit_price": money(a.fee), "taxable": False, "date": a.date.isoformat()}


def _appointment_build(source_id, patient):
    from hms.models import Appointment

    a = Appointment.objects.filter(pk=source_id, patient=patient, status=Appointment.Status.COMPLETED).select_related("doctor").first()
    if a is None:
        raise ValidationError({"sources": f"Appointment {source_id} is not a completed visit of this patient."})
    return _appointment_line(a)


def _admissions_unbilled(patient):
    from admissions.models import Admission

    qs = (Admission.objects.filter(patient=patient, status__in=[Admission.Status.DISCHARGED, Admission.Status.DECEASED])
          .exclude(pk__in=_billed_ids("admission")).order_by("-admitted_at"))
    return [line for line in (_admission_line(a) for a in qs) if line["unit_price"] > 0]


def _admission_line(a):
    from admissions.services import bed_charges

    charges = bed_charges(a)
    days = Decimal(charges["days"] or 1)
    total = money(charges["total"])
    wards = ", ".join(dict.fromkeys(line["ward"] for line in charges["lines"]))
    return {"source_type": "admission", "source_id": a.pk, "category": ServiceCharge.Category.ADMISSION,
            "description": f"Bed charges · {a.admission_no} · {wards}", "quantity": days,
            "unit_price": money(total / days) if days else total, "line_total": total, "taxable": False,
            "date": a.admitted_at.date().isoformat()}


def _admission_build(source_id, patient):
    from admissions.models import Admission

    a = Admission.objects.filter(pk=source_id, patient=patient).first()
    if a is None or a.status not in (Admission.Status.DISCHARGED, Admission.Status.DECEASED):
        raise ValidationError({"sources": "Bed charges are billed after discharge."})
    return _admission_line(a)


register_source("appointment", _appointments_unbilled, _appointment_build)
register_source("admission", _admissions_unbilled, _admission_build)


def unbilled_items(patient):
    rows = []
    for source_type, (list_fn, _) in SOURCES.items():
        rows.extend(list_fn(patient))
    return sorted(rows, key=lambda r: r.get("date", ""), reverse=True)


# --------------------------------------------------------------------------- invoices
def _lock(invoice) -> Invoice:
    return Invoice.objects.select_for_update().get(pk=invoice.pk)


def _assert_editable(invoice):
    if invoice.is_locked:
        raise ValidationError({"detail": "This invoice already has payments or is closed, so its items can't change."})


def _create_item(invoice, line):
    data = {k: line[k] for k in ("source_type", "source_id", "category", "description", "quantity", "unit_price", "taxable") if k in line}
    item = InvoiceItem(invoice=invoice, **data)
    if "line_total" in line and line["line_total"] is not None:
        # Admission stays: the exact total (unit price is an average). Keep it exact.
        item.save()
        InvoiceItem.objects.filter(pk=item.pk).update(line_total=money(line["line_total"]))
    else:
        item.save()
    return item


@transaction.atomic
def create_invoice(*, patient, user, sources=(), items=(), admission=None, notes="", due_date=None) -> Invoice:
    if patient.deleted_at:
        raise ValidationError({"patient": "This patient record is archived."})
    default_tax = TaxRate.objects.filter(is_default=True, is_active=True).first()
    invoice = Invoice.objects.create(patient=patient, admission=admission, notes=notes, due_date=due_date,
                                     created_by=user, tax_rate=default_tax, tax_percent=default_tax.percent if default_tax else ZERO)
    try:
        with transaction.atomic():
            for ref in sources:
                source_type, source_id = ref.get("source_type"), ref.get("source_id")
                if source_type not in SOURCES:
                    raise ValidationError({"sources": f"Unknown item type “{source_type}”."})
                line = SOURCES[source_type][1](source_id, patient)
                _create_item(invoice, line)
                if source_type == "admission" and invoice.admission_id is None:
                    invoice.admission_id = source_id
            for line in items:
                _create_item(invoice, _custom_line(line))
    except IntegrityError:
        raise ValidationError({"sources": "One of these items is already on another invoice."})
    invoice.save(update_fields=["admission"])
    invoice.recalculate()
    return invoice


def _custom_line(line):
    service = line.get("service")
    if service is not None:
        if not isinstance(service, ServiceCharge):
            service = ServiceCharge.objects.filter(pk=service, is_active=True).first()
            if service is None:
                raise ValidationError({"items": "Unknown or inactive service."})
        return {"category": service.category, "description": line.get("description") or service.name,
                "quantity": money(line.get("quantity") or 1), "unit_price": service.price, "taxable": service.taxable,
                "source_type": "", "source_id": None}
    description = str(line.get("description", "")).strip()
    if not description:
        raise ValidationError({"items": "Each custom item needs a description."})
    price = money(line.get("unit_price"))
    qty = money(line.get("quantity") or 1)
    if price < 0 or qty <= 0:
        raise ValidationError({"items": "Quantity must be positive and price can't be negative."})
    return {"category": line.get("category") or ServiceCharge.Category.OTHER, "description": description[:255],
            "quantity": qty, "unit_price": price, "taxable": bool(line.get("taxable", False)), "source_type": "", "source_id": None}


@transaction.atomic
def add_items(invoice, *, sources=(), items=()):
    invoice = _lock(invoice)
    _assert_editable(invoice)
    try:
        with transaction.atomic():
            for ref in sources:
                source_type = ref.get("source_type")
                if source_type not in SOURCES:
                    raise ValidationError({"sources": f"Unknown item type “{source_type}”."})
                _create_item(invoice, SOURCES[source_type][1](ref.get("source_id"), invoice.patient))
            for line in items:
                _create_item(invoice, _custom_line(line))
    except IntegrityError:
        raise ValidationError({"sources": "That item is already on another invoice."})
    invoice.recalculate()
    return invoice


@transaction.atomic
def update_item(item, *, quantity=None, unit_price=None, description=None):
    invoice = _lock(item.invoice)
    _assert_editable(invoice)
    if item.source_type and (
        (unit_price is not None and money(unit_price) != item.unit_price) or (quantity is not None and money(quantity) != item.quantity)
    ):
        raise ValidationError({"unit_price": "Quantity and price of appointments and admissions come from their records."})
    if quantity is not None:
        if money(quantity) <= 0:
            raise ValidationError({"quantity": "Quantity must be positive."})
        item.quantity = money(quantity)
    if unit_price is not None:
        if money(unit_price) < 0:
            raise ValidationError({"unit_price": "Price can't be negative."})
        item.unit_price = money(unit_price)
    if description:
        item.description = description[:255]
    if item.source_type:
        # Sourced lines keep their stored exact total (admission lines: unit price is only an average).
        item.save(update_fields=["description"])
    else:
        item.save()
    invoice.recalculate()
    return invoice


@transaction.atomic
def remove_item(item):
    invoice = _lock(item.invoice)
    _assert_editable(invoice)
    item.delete()
    invoice.recalculate()
    return invoice


@transaction.atomic
def set_discount(invoice, *, user, discount_type, value, reason):
    if not has_perm_code(user, "billing.discount"):
        raise PermissionDenied("Your role can't give discounts.")
    invoice = _lock(invoice)
    _assert_editable(invoice)
    value = money(value)
    if discount_type not in Invoice.DiscountType.values:
        raise ValidationError({"discount_type": "Choose none, percent or amount."})
    if value < 0 or (discount_type == Invoice.DiscountType.PERCENT and value > 100):
        raise ValidationError({"discount_value": "Percent must be 0–100; amounts can't be negative."})
    if discount_type == Invoice.DiscountType.AMOUNT and value > invoice.subtotal:
        raise ValidationError({"discount_value": "Discount can't be more than the subtotal."})
    if discount_type != Invoice.DiscountType.NONE and value > 0 and not reason.strip():
        raise ValidationError({"discount_reason": "Give a reason for the discount."})
    invoice.discount_type = discount_type if value > 0 else Invoice.DiscountType.NONE
    invoice.discount_value = value
    invoice.discount_reason = reason.strip()[:255]
    invoice.discount_by = user if value > 0 else None
    invoice.save(update_fields=["discount_type", "discount_value", "discount_reason", "discount_by", "updated_at"])
    invoice.recalculate()
    return invoice


@transaction.atomic
def set_tax(invoice, *, tax_rate):
    invoice = _lock(invoice)
    _assert_editable(invoice)
    invoice.tax_rate = tax_rate
    invoice.tax_percent = tax_rate.percent if tax_rate else ZERO
    invoice.save(update_fields=["tax_rate", "tax_percent", "updated_at"])
    invoice.recalculate()
    return invoice


@transaction.atomic
def issue(invoice):
    invoice = _lock(invoice)
    if invoice.status != Invoice.Status.DRAFT:
        return invoice
    if not invoice.items.filter(is_void=False).exists():
        raise ValidationError({"detail": "Add at least one item before issuing."})
    invoice.status = Invoice.Status.ISSUED
    invoice.issued_at = timezone.now()
    if invoice.due_date is None:
        invoice.due_date = timezone.localdate()
    invoice.save(update_fields=["status", "issued_at", "due_date", "updated_at"])
    invoice.recalculate()
    return invoice


@transaction.atomic
def cancel_invoice(invoice, *, reason):
    invoice = _lock(invoice)
    if invoice.status == Invoice.Status.CANCELLED:
        return invoice
    if invoice.net_paid > 0:
        raise ValidationError({"detail": "Refund the payments before cancelling this invoice."})
    if invoice.payments.filter(status=Payment.Status.PENDING).exists():
        raise ValidationError({"detail": "An online payment for this invoice is still pending."})
    invoice.items.update(is_void=True)  # frees the billed appointments/admissions to be billed again
    invoice.status = Invoice.Status.CANCELLED
    invoice.cancel_reason = reason[:255]
    invoice.save(update_fields=["status", "cancel_reason", "updated_at"])
    return invoice


# --------------------------------------------------------------------------- payments
TRX_RULES = {
    Payment.Method.BKASH: (re.compile(r"^[A-Z0-9]{8,12}$"), "Enter the bKash transaction ID (8–12 letters/numbers, e.g. 9GH4K2L1PQ)."),
    Payment.Method.NAGAD: (re.compile(r"^[A-Z0-9]{6,20}$"), "Enter the Nagad transaction ID."),
    Payment.Method.BANK: (re.compile(r"^.{3,100}$"), "Enter the bank reference or cheque number."),
    Payment.Method.CARD: (re.compile(r"^(\d{4}|[A-Z0-9-]{4,40})?$"), "For cards, enter only the last 4 digits or the POS slip number."),
}


def _clean_reference(method, reference):
    reference = (reference or "").strip().upper() if method in (Payment.Method.BKASH, Payment.Method.NAGAD) else (reference or "").strip()
    rule = TRX_RULES.get(method)
    if rule and not rule[0].match(reference):
        raise ValidationError({"reference": rule[1]})
    if method == Payment.Method.CARD and re.search(r"\d{12,}", reference):
        raise ValidationError({"reference": "Never enter a full card number. Use the last 4 digits only."})
    return reference


def _duplicate_reference(method, reference):
    if method in (Payment.Method.BKASH, Payment.Method.NAGAD) and reference:
        return Payment.objects.filter(method=method, reference=reference, status=Payment.Status.COMPLETED).exists()
    return False


@transaction.atomic
def record_payment(invoice, *, amount, method, user, reference="", notes="") -> Payment:
    if method == Payment.Method.SSLCOMMERZ:
        raise ValidationError({"method": "Online payments are confirmed by the gateway, not entered by hand."})
    if method not in Payment.Method.values:
        raise ValidationError({"method": "Unknown payment method."})
    invoice = _lock(invoice)
    if invoice.status in (Invoice.Status.CANCELLED, Invoice.Status.REFUNDED):
        raise ValidationError({"detail": "This invoice is closed."})
    if invoice.status == Invoice.Status.DRAFT:
        issue(invoice)
        invoice = _lock(invoice)
    amount = money(amount)
    if amount <= 0:
        raise ValidationError({"amount": "Amount must be more than zero."})
    if amount > invoice.balance:
        raise ValidationError({"amount": f"Amount is more than the balance due ({invoice.balance})."})
    reference = _clean_reference(method, reference)
    if _duplicate_reference(method, reference):
        raise ValidationError({"reference": "This transaction ID has already been used for another payment."})
    payment = Payment.objects.create(invoice=invoice, amount=amount, method=method, reference=reference, notes=notes[:255],
                                     status=Payment.Status.COMPLETED, paid_at=timezone.now(), received_by=user)
    invoice.amount_paid = money(invoice.amount_paid + amount)
    invoice.save(update_fields=["amount_paid", "updated_at"])
    invoice.recalculate()
    return payment


@transaction.atomic
def complete_online_payment(payment, *, validated):
    """Mark a pending gateway payment completed after the gateway's own validation. Idempotent."""
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    if payment.status == Payment.Status.COMPLETED:
        return payment
    invoice = _lock(payment.invoice)
    amount = money(validated.get("amount"))
    if amount != payment.amount or validated.get("currency", "BDT") != "BDT":
        payment.status = Payment.Status.FAILED
        payment.gateway_response = {**payment.gateway_response, "mismatch": {"amount": str(amount), "currency": validated.get("currency")}}
        payment.save(update_fields=["status", "gateway_response", "updated_at"])
        return payment
    if invoice.status in (Invoice.Status.CANCELLED, Invoice.Status.REFUNDED) or amount > invoice.balance:
        # Money arrived but can't be applied to a balance: record it and flag it so staff refund it.
        payment.notes = "Received after the invoice was settled or cancelled. Refund this payment."
    payment.status = Payment.Status.COMPLETED
    payment.paid_at = timezone.now()
    payment.gateway_val_id = str(validated.get("val_id", ""))[:100]
    payment.gateway_card_type = str(validated.get("card_type", ""))[:50]
    payment.reference = str(validated.get("bank_tran_id", ""))[:100]
    payment.gateway_response = {k: validated.get(k) for k in ("status", "tran_date", "card_type", "card_brand", "card_issuer",
                                                               "bank_tran_id", "amount", "store_amount", "currency", "risk_level", "risk_title")}
    payment.save()
    invoice.amount_paid = money(invoice.amount_paid + amount)
    invoice.save(update_fields=["amount_paid", "updated_at"])
    invoice.recalculate()
    return payment


@transaction.atomic
def refund_payment(payment, *, amount, reason, user, method=None, reference="") -> Refund:
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    invoice = _lock(payment.invoice)
    amount = money(amount)
    if payment.status != Payment.Status.COMPLETED:
        raise ValidationError({"detail": "Only completed payments can be refunded."})
    if amount <= 0 or amount > payment.refundable:
        raise ValidationError({"amount": f"Refund must be between 0 and {payment.refundable}."})
    if not reason.strip():
        raise ValidationError({"reason": "Give a reason for the refund."})
    refund = Refund.objects.create(payment=payment, invoice=invoice, amount=amount, method=method or payment.method,
                                   reference=reference.strip()[:100], reason=reason.strip()[:255], refunded_by=user)
    payment.amount_refunded = money(payment.amount_refunded + amount)
    payment.save(update_fields=["amount_refunded", "updated_at"])
    invoice.amount_refunded = money(invoice.amount_refunded + amount)
    invoice.save(update_fields=["amount_refunded", "updated_at"])
    invoice.recalculate()
    return refund


def due_invoices():
    return Invoice.objects.filter(status__in=[Invoice.Status.ISSUED, Invoice.Status.PARTIALLY_PAID]).filter(~Q(total=0))
