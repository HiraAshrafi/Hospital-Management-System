import logging
import uuid
from datetime import timedelta

import django_filters
from django.conf import settings
from django.db import transaction
from django.db.models import Count, DecimalField, F, Q, Sum, Value
from django.db.models.functions import Coalesce, TruncDate
from django.http import HttpResponseRedirect
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from audit.mixins import AuditedViewSetMixin
from audit.models import AuditLog
from audit.services import log_action
from hms.models import Patient

from . import services
from .gateways import sslcommerz
from .models import ZERO, Invoice, Payment, Refund, ServiceCharge, TaxRate, money
from .serializers import (
    AddItemsSerializer, InvoiceCreateSerializer, InvoiceListSerializer, InvoiceSerializer, PaySerializer, PaymentSerializer,
    RefundCreateSerializer, RefundSerializer, ServiceChargeSerializer, TaxRateSerializer,
)

logger = logging.getLogger(__name__)
ZERO_MONEY = Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2))


class TaxRateViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    serializer_class = TaxRateSerializer
    queryset = TaxRate.objects.all()
    pagination_class = None
    audit_module = "billing"
    rbac_perms = {"read": "billing.view", "*": "billing.manage"}

    def _save_create(self, serializer):
        with transaction.atomic():
            if serializer.validated_data.get("is_default"):
                TaxRate.objects.update(is_default=False)
            serializer.save()

    def _save_update(self, serializer):
        with transaction.atomic():
            if serializer.validated_data.get("is_default"):
                TaxRate.objects.exclude(pk=serializer.instance.pk).update(is_default=False)
            serializer.save()


class ServiceChargeViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    serializer_class = ServiceChargeSerializer
    queryset = ServiceCharge.objects.all()
    filterset_fields = ["category", "is_active"]
    search_fields = ["code", "name"]
    ordering_fields = ["name", "price", "category"]
    audit_module = "billing"
    rbac_perms = {"read": "billing.view", "*": "billing.manage"}


# ============================================================================ invoices
class InvoiceFilter(django_filters.FilterSet):
    date_from = django_filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    date_to = django_filters.DateFilter(field_name="created_at", lookup_expr="date__lte")
    due = django_filters.BooleanFilter(method="filter_due")
    overdue = django_filters.BooleanFilter(method="filter_overdue")

    class Meta:
        model = Invoice
        fields = ["status", "patient", "admission"]

    def filter_due(self, qs, name, value):
        cond = Q(status__in=[Invoice.Status.ISSUED, Invoice.Status.PARTIALLY_PAID])
        return qs.filter(cond) if value else qs.exclude(cond)

    def filter_overdue(self, qs, name, value):
        cond = Q(status__in=[Invoice.Status.ISSUED, Invoice.Status.PARTIALLY_PAID], due_date__lt=timezone.localdate())
        return qs.filter(cond) if value else qs


class InvoiceViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    filterset_class = InvoiceFilter
    search_fields = ["invoice_no", "patient__first_name", "patient__last_name", "patient__mrn", "patient__phone"]
    ordering_fields = ["created_at", "total", "due_date", "issued_at"]
    rbac_perms = {
        "read": "billing.view", "unbilled": "billing.manage", "stats": "billing.view",
        "create": "billing.manage", "add_items": "billing.manage", "item": "billing.manage", "tax": "billing.manage",
        "issue": "billing.manage", "cancel": "billing.manage", "delete": "billing.manage",
        "discount": "billing.discount", "pay": "billing.collect", "pay_online": "billing.collect",
    }

    def get_queryset(self):
        qs = Invoice.objects.select_related("patient", "admission", "discount_by", "created_by")
        if self.action == "retrieve":
            qs = qs.prefetch_related("payments__received_by", "refunds__refunded_by", "refunds__payment")
        return qs.annotate(item_count=Count("items", filter=Q(items__is_void=False)))

    def get_serializer_class(self):
        return InvoiceListSerializer if self.action == "list" else InvoiceSerializer

    def _detail(self, invoice, code=status.HTTP_200_OK):
        return Response(InvoiceSerializer(self.get_queryset().get(pk=invoice.pk), context=self.get_serializer_context()).data, status=code)

    def _patient(self, pk):
        patient = Patient.objects.filter(pk=pk).first()
        if patient is None:
            raise ValidationError({"patient": "Patient not found."})
        return patient

    @action(detail=False, methods=["get"])
    def unbilled(self, request):
        """Completed visits, discharged admissions (and later lab tests / pharmacy sales) not yet on an invoice."""
        patient = self._patient(request.query_params.get("patient"))
        return Response(services.unbilled_items(patient))

    def create(self, request, *args, **kwargs):
        body = InvoiceCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        data = body.validated_data
        with transaction.atomic():
            invoice = services.create_invoice(patient=self._patient(data["patient"]), user=request.user,
                                              sources=data.get("sources", []), items=data.get("items", []),
                                              notes=data.get("notes", ""), due_date=data.get("due_date"))
            if data.get("issue"):
                invoice = services.issue(invoice)
            log_action(request, AuditLog.Action.CREATE, invoice, module="billing",
                       message=f"{invoice.items.count()} item(s), total {invoice.total}")
        return self._detail(invoice, status.HTTP_201_CREATED)

    def destroy(self, request, *args, **kwargs):
        invoice = self.get_object()
        if invoice.status != Invoice.Status.DRAFT or invoice.payments.exists():
            return Response({"detail": "Only unpaid drafts can be deleted. Cancel issued invoices instead."}, status=status.HTTP_400_BAD_REQUEST)
        log_action(request, AuditLog.Action.DELETE, invoice, module="billing", object_id=invoice.pk)
        invoice.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"])
    def add_items(self, request, pk=None):
        body = AddItemsSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        invoice = services.add_items(self.get_object(), sources=body.validated_data.get("sources", []),
                                     items=body.validated_data.get("items", []))
        log_action(request, AuditLog.Action.UPDATE, invoice, module="billing", message="Items added")
        return self._detail(invoice)

    @action(detail=True, methods=["patch", "delete"], url_path=r"items/(?P<item_id>\d+)")
    def item(self, request, pk=None, item_id=None):
        invoice = self.get_object()
        item = invoice.items.filter(pk=item_id, is_void=False).first()
        if item is None:
            return Response({"detail": "Item not found."}, status=status.HTTP_404_NOT_FOUND)
        if request.method == "DELETE":
            text = item.description
            invoice = services.remove_item(item)
            log_action(request, AuditLog.Action.UPDATE, invoice, module="billing", message=f"Removed item: {text}")
        else:
            invoice = services.update_item(item, quantity=request.data.get("quantity"), unit_price=request.data.get("unit_price"),
                                           description=request.data.get("description"))
            log_action(request, AuditLog.Action.UPDATE, invoice, module="billing", message=f"Changed item: {item.description}")
        return self._detail(invoice)

    @action(detail=True, methods=["post"])
    def discount(self, request, pk=None):
        invoice = services.set_discount(self.get_object(), user=request.user, discount_type=request.data.get("discount_type", "none"),
                                        value=request.data.get("discount_value") or 0, reason=str(request.data.get("discount_reason", "")))
        log_action(request, AuditLog.Action.UPDATE, invoice, module="billing",
                   message=f"Discount {invoice.discount_amount} ({invoice.discount_reason or 'removed'})")
        return self._detail(invoice)

    @action(detail=True, methods=["post"])
    def tax(self, request, pk=None):
        rate_id = request.data.get("tax_rate")
        rate = TaxRate.objects.filter(pk=rate_id, is_active=True).first() if rate_id else None
        if rate_id and rate is None:
            raise ValidationError({"tax_rate": "Unknown tax rate."})
        return self._detail(services.set_tax(self.get_object(), tax_rate=rate))

    @action(detail=True, methods=["post"])
    def issue(self, request, pk=None):
        invoice = services.issue(self.get_object())
        log_action(request, AuditLog.Action.STATUS, invoice, module="billing", changes={"status": ["draft", invoice.status]})
        return self._detail(invoice)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        reason = str(request.data.get("reason", "")).strip()
        if not reason:
            raise ValidationError({"reason": "Give a reason for cancelling."})
        invoice = services.cancel_invoice(self.get_object(), reason=reason)
        log_action(request, AuditLog.Action.STATUS, invoice, module="billing", changes={"status": ["", "cancelled"]}, message=reason)
        return self._detail(invoice)

    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        body = PaySerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        payment = services.record_payment(self.get_object(), amount=d["amount"], method=d["method"], user=request.user,
                                          reference=d.get("reference", ""), notes=d.get("notes", ""))
        log_action(request, AuditLog.Action.PAYMENT, payment, module="billing",
                   message=f"{payment.get_method_display()} {payment.amount} for {payment.invoice.invoice_no}")
        return self._detail(payment.invoice, status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def pay_online(self, request, pk=None):
        """Start an SSLCommerz payment for the balance (or a part of it). Returns the gateway page URL."""
        invoice = self.get_object()
        if invoice.status in (Invoice.Status.CANCELLED, Invoice.Status.REFUNDED, Invoice.Status.PAID):
            raise ValidationError({"detail": "This invoice has nothing to pay."})
        if invoice.status == Invoice.Status.DRAFT:
            invoice = services.issue(invoice)
        amount = money(request.data.get("amount") or invoice.balance)
        if amount <= 0 or amount > invoice.balance:
            raise ValidationError({"amount": f"Amount must be between 0 and {invoice.balance}."})
        if not sslcommerz.is_configured():
            return Response({"detail": "Online payment is not set up yet. Add the SSLCommerz store ID and password to backend/.env."},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        tran_id = f"{invoice.invoice_no}-{uuid.uuid4().hex[:10]}"
        payment = Payment.objects.create(invoice=invoice, amount=amount, method=Payment.Method.SSLCOMMERZ,
                                         status=Payment.Status.PENDING, gateway_tran_id=tran_id, received_by=request.user)
        p = invoice.patient
        try:
            url = sslcommerz.create_session(tran_id=tran_id, amount=amount, invoice=invoice.invoice_no,
                                            customer={"name": p.full_name, "email": p.email, "phone": p.phone, "address": p.address, "city": p.city})
        except sslcommerz.GatewayError as exc:
            payment.status = Payment.Status.FAILED
            payment.notes = str(exc)[:255]
            payment.save(update_fields=["status", "notes", "updated_at"])
            return Response({"detail": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        log_action(request, AuditLog.Action.PAYMENT, payment, module="billing", message=f"Online payment started for {amount}")
        return Response({"gateway_url": url, "payment": payment.pk, "tran_id": tran_id})

    @action(detail=False, methods=["get"])
    def stats(self, request):
        today = timezone.localdate()
        month_start = today.replace(day=1)
        done = Payment.objects.filter(status=Payment.Status.COMPLETED)
        refunds = Refund.objects.all()

        def total(qs, field="amount"):
            return money(qs.aggregate(v=Coalesce(Sum(field), ZERO_MONEY))["v"])

        due = services.due_invoices()
        outstanding = money(due.aggregate(v=Coalesce(Sum(F("total") - F("amount_paid") + F("amount_refunded")), ZERO_MONEY))["v"])
        by_method = list(done.filter(paid_at__date__gte=month_start).values("method")
                         .annotate(amount=Coalesce(Sum("amount"), ZERO_MONEY), count=Count("id")).order_by("-amount"))
        daily = (done.filter(paid_at__date__gte=today - timedelta(days=29)).annotate(day=TruncDate("paid_at"))
                 .values("day").annotate(amount=Coalesce(Sum("amount"), ZERO_MONEY)).order_by("day"))
        return Response({
            "collected_today": total(done.filter(paid_at__date=today)),
            "collected_month": total(done.filter(paid_at__date__gte=month_start)),
            "refunded_month": total(refunds.filter(created_at__date__gte=month_start)),
            "outstanding": outstanding,
            "due_count": due.count(),
            "overdue_count": due.filter(due_date__lt=today).count(),
            "draft_count": Invoice.objects.filter(status=Invoice.Status.DRAFT).count(),
            "by_method": [{"method": r["method"], "label": Payment.Method(r["method"]).label, "amount": money(r["amount"]), "count": r["count"]} for r in by_method],
            "daily": [{"date": r["day"].isoformat(), "amount": money(r["amount"])} for r in daily],
        })


# ============================================================================ payments & refunds
class PaymentFilter(django_filters.FilterSet):
    date_from = django_filters.DateFilter(field_name="paid_at", lookup_expr="date__gte")
    date_to = django_filters.DateFilter(field_name="paid_at", lookup_expr="date__lte")
    patient = django_filters.NumberFilter(field_name="invoice__patient")

    class Meta:
        model = Payment
        fields = ["method", "status", "invoice"]


class PaymentViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = PaymentSerializer
    filterset_class = PaymentFilter
    search_fields = ["payment_no", "reference", "invoice__invoice_no", "invoice__patient__first_name",
                     "invoice__patient__last_name", "invoice__patient__mrn"]
    ordering_fields = ["paid_at", "amount", "created_at"]
    rbac_perms = {"read": "billing.view", "refund": "billing.refund"}

    def get_queryset(self):
        return Payment.objects.select_related("invoice", "invoice__patient", "received_by")

    @action(detail=True, methods=["post"])
    def refund(self, request, pk=None):
        body = RefundCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        refund = services.refund_payment(self.get_object(), amount=d["amount"], reason=d["reason"], user=request.user,
                                         method=d.get("method"), reference=d.get("reference", ""))
        log_action(request, AuditLog.Action.PAYMENT, refund, module="billing",
                   message=f"Refund {refund.amount} on {refund.payment.payment_no}: {refund.reason}")
        return Response(RefundSerializer(refund).data, status=status.HTTP_201_CREATED)


class RefundViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = RefundSerializer
    filterset_fields = ["method", "invoice"]
    search_fields = ["refund_no", "reason", "invoice__invoice_no"]
    rbac_perms = {"read": "billing.view"}

    def get_queryset(self):
        return Refund.objects.select_related("payment", "invoice", "invoice__patient", "refunded_by")


# ============================================================================ SSLCommerz callbacks (public)
def _confirm(data):
    """Validate a gateway callback and apply it. Returns (payment or None, outcome)."""
    tran_id, val_id = data.get("tran_id"), data.get("val_id")
    payment = Payment.objects.filter(gateway_tran_id=tran_id, method=Payment.Method.SSLCOMMERZ).select_related("invoice").first() if tran_id else None
    if payment is None:
        return None, "unknown"
    if not val_id:
        return payment, "failed"
    try:
        result = sslcommerz.validate(val_id)
    except sslcommerz.GatewayError:
        logger.exception("SSLCommerz validation failed for %s", tran_id)
        return payment, "pending"
    if result.get("status") in ("VALID", "VALIDATED") and result.get("tran_id") == tran_id:
        payment = services.complete_online_payment(payment, validated=result)
        log_action(None, AuditLog.Action.PAYMENT, payment, module="billing",
                   message=f"Online payment confirmed by SSLCommerz ({payment.gateway_card_type or 'gateway'})")
        return payment, "success" if payment.status == Payment.Status.COMPLETED else "failed"
    return payment, "failed"


@extend_schema(exclude=True)
class SSLCommerzIPNView(APIView):
    """Server-to-server notification from SSLCommerz. Trusts nothing until validated with SSLCommerz."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "tracking"

    def post(self, request):
        data = request.data.dict() if hasattr(request.data, "dict") else dict(request.data)
        if not sslcommerz.verify_signature(data):
            logger.warning("SSLCommerz IPN with a bad signature for tran_id=%s", data.get("tran_id"))
            return Response({"detail": "Bad signature."}, status=status.HTTP_400_BAD_REQUEST)
        payment, outcome = _confirm(data)
        if payment is not None and outcome == "failed" and payment.status == Payment.Status.PENDING:
            payment.status = Payment.Status.FAILED
            payment.save(update_fields=["status", "updated_at"])
        return Response({"result": outcome})


@extend_schema(exclude=True)
class SSLCommerzReturnView(APIView):
    """Where the gateway sends the customer's browser back. Validates, then redirects to the invoice page."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def _handle(self, request, result):
        data = request.data.dict() if hasattr(request.data, "dict") else dict(request.data)
        data = data or request.query_params.dict()
        payment, outcome = (None, "unknown")
        if result == "success":
            payment, outcome = _confirm(data)
        else:
            payment = Payment.objects.filter(gateway_tran_id=data.get("tran_id"), status=Payment.Status.PENDING).first()
            # This endpoint is public: only a callback signed by SSLCommerz may close a pending payment.
            if payment and sslcommerz.verify_signature(data):
                payment.status = Payment.Status.CANCELLED if result == "cancel" else Payment.Status.FAILED
                payment.save(update_fields=["status", "updated_at"])
            outcome = "cancelled" if result == "cancel" else "failed"
        target = f"{settings.FRONTEND_URL.rstrip('/')}/billing/{payment.invoice_id}" if payment else f"{settings.FRONTEND_URL.rstrip('/')}/billing"
        return HttpResponseRedirect(f"{target}?payment={outcome}")

    def post(self, request, result):
        return self._handle(request, result)

    def get(self, request, result):
        return self._handle(request, result)
