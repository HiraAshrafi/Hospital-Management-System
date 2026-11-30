"""
Invoices, line items, payments and refunds. All money is Decimal (2 places); totals are always recomputed
on the server from the items (see Invoice.recalculate) and never taken from the client.
"""
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.conf import settings
from django.db import models
from django.db.models import F, Q, Sum
from django.utils import timezone
from core.tenancy import TenantOwnedModel

ZERO = Decimal("0.00")


def money(value) -> Decimal:
    try:
        return Decimal(value or 0).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        # Raw request values (amount, quantity, price, discount) reach here; answer 400, not 500.
        from rest_framework.exceptions import ValidationError

        raise ValidationError({"amount": f"“{value}” is not a valid amount."})


class TaxRate(TenantOwnedModel):
    name = models.CharField(max_length=60)
    percent = models.DecimalField(max_digits=5, decimal_places=2)
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-is_default", "name"]
        constraints = [
            models.CheckConstraint(condition=Q(percent__gte=0) & Q(percent__lte=100), name="tax_percent_range"),
            models.UniqueConstraint(fields=["tenant"], condition=Q(is_default=True), name="one_default_tax_rate_per_tenant"),
            models.UniqueConstraint(fields=["tenant", "name"], name="unique_tax_rate_name_per_tenant"),
        ]

    def __str__(self):
        return f"{self.name} ({self.percent}%)"


class ServiceCharge(TenantOwnedModel):
    """Price list: procedures and services that can be added to an invoice."""

    class Category(models.TextChoices):
        CONSULTATION = "consultation", "Consultation"
        ADMISSION = "admission", "Admission / bed"
        PROCEDURE = "procedure", "Procedure"
        LABORATORY = "laboratory", "Laboratory"
        PHARMACY = "pharmacy", "Pharmacy"
        IMAGING = "imaging", "Imaging"
        AMBULANCE = "ambulance", "Ambulance"
        SERVICE = "service", "Service"
        OTHER = "other", "Other"

    code = models.CharField(max_length=20)
    name = models.CharField(max_length=150)
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.SERVICE)
    price = models.DecimalField(max_digits=12, decimal_places=2)
    taxable = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["category", "name"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "code"], name="unique_service_code_per_tenant"),models.CheckConstraint(condition=Q(price__gte=0), name="service_price_not_negative")]

    def __str__(self):
        return f"{self.code} {self.name}"


class Invoice(TenantOwnedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ISSUED = "issued", "Unpaid"
        PARTIALLY_PAID = "partially_paid", "Partially paid"
        PAID = "paid", "Paid"
        CANCELLED = "cancelled", "Cancelled"
        REFUNDED = "refunded", "Refunded"

    class DiscountType(models.TextChoices):
        NONE = "none", "No discount"
        PERCENT = "percent", "Percent"
        AMOUNT = "amount", "Fixed amount"

    invoice_no = models.CharField(max_length=20, unique=True, null=True, blank=True, editable=False)
    patient = models.ForeignKey("hms.Patient", on_delete=models.PROTECT, related_name="invoices")
    admission = models.ForeignKey("admissions.Admission", null=True, blank=True, on_delete=models.PROTECT, related_name="invoices")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT, db_index=True)
    issued_at = models.DateTimeField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)

    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    discount_type = models.CharField(max_length=10, choices=DiscountType.choices, default=DiscountType.NONE)
    discount_value = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    discount_reason = models.CharField(max_length=255, blank=True)
    discount_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    tax_rate = models.ForeignKey(TaxRate, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    tax_percent = models.DecimalField(max_digits=5, decimal_places=2, default=ZERO)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    amount_paid = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    amount_refunded = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)

    notes = models.TextField(blank=True)
    cancel_reason = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    branch = models.ForeignKey("tenancy.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    tenant_parent = "patient"
    tenant_related = ('admission', 'branch')

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["patient", "-created_at"]), models.Index(fields=["status", "due_date"])]
        constraints = [
            models.CheckConstraint(condition=Q(total__gte=0), name="invoice_total_not_negative"),
            models.CheckConstraint(condition=Q(amount_paid__gte=0) & Q(amount_refunded__gte=0), name="invoice_amounts_not_negative"),
            models.CheckConstraint(condition=Q(amount_refunded__lte=F("amount_paid")), name="refund_not_more_than_paid"),
            models.CheckConstraint(condition=Q(discount_amount__lte=F("subtotal")), name="discount_not_more_than_subtotal"),
        ]

    def __str__(self):
        return self.invoice_no or f"Draft #{self.pk}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.invoice_no:
            self.invoice_no = f"INV{self.created_at:%y}{self.pk:06d}"
            super().save(update_fields=["invoice_no"])

    @property
    def net_paid(self) -> Decimal:
        return money(self.amount_paid - self.amount_refunded)

    @property
    def balance(self) -> Decimal:
        if self.status == self.Status.CANCELLED:
            return ZERO
        return money(max(ZERO, self.total - self.net_paid))

    @property
    def is_locked(self) -> bool:
        """Items and discount can't change once money has been taken or the invoice is closed."""
        return self.status in (self.Status.CANCELLED, self.Status.REFUNDED) or self.amount_paid > 0

    def recalculate(self, save=True):
        items = self.items.filter(is_void=False)
        subtotal = money(items.aggregate(s=Sum("line_total"))["s"])
        if self.discount_type == self.DiscountType.PERCENT:
            discount = money(subtotal * min(self.discount_value, Decimal(100)) / 100)
        elif self.discount_type == self.DiscountType.AMOUNT:
            discount = money(min(self.discount_value, subtotal))
        else:
            discount = ZERO
        taxable = money(items.filter(taxable=True).aggregate(s=Sum("line_total"))["s"])
        # The invoice discount is spread proportionally, so tax applies to the discounted taxable part.
        taxable_after_discount = money(taxable - (discount * taxable / subtotal if subtotal else ZERO))
        tax = money(taxable_after_discount * self.tax_percent / 100)
        self.subtotal, self.discount_amount, self.tax_amount = subtotal, discount, tax
        self.total = money(subtotal - discount + tax)
        self.refresh_status()
        if save:
            self.save(update_fields=["subtotal", "discount_amount", "tax_amount", "total", "status", "updated_at"])

    def refresh_status(self):
        if self.status in (self.Status.DRAFT, self.Status.CANCELLED):
            return
        if self.amount_refunded > 0 and self.net_paid <= 0:
            self.status = self.Status.REFUNDED
        elif self.total > 0 and self.net_paid >= self.total:
            self.status = self.Status.PAID
        elif self.net_paid > 0:
            self.status = self.Status.PARTIALLY_PAID
        elif self.total == 0 and self.amount_paid == 0:
            self.status = self.Status.PAID
        else:
            self.status = self.Status.ISSUED


class InvoiceItem(TenantOwnedModel):
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="items")
    category = models.CharField(max_length=20, choices=ServiceCharge.Category.choices, default=ServiceCharge.Category.SERVICE)
    description = models.CharField(max_length=255)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("1"))
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    taxable = models.BooleanField(default=False)
    line_total = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    # What this line bills, e.g. "appointment:12", "admission:9". One live line per source = no double billing.
    source_type = models.CharField(max_length=30, blank=True)
    source_id = models.PositiveIntegerField(null=True, blank=True)
    service = models.ForeignKey(ServiceCharge, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    is_void = models.BooleanField(default=False, help_text="Set when the invoice is cancelled")
    created_at = models.DateTimeField(auto_now_add=True)

    tenant_parent = "invoice"
    tenant_related = ('service',)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["source_type", "source_id"], condition=Q(is_void=False) & ~Q(source_type=""),
                                    name="bill_each_source_once"),
            models.CheckConstraint(condition=Q(quantity__gt=0), name="item_quantity_positive"),
            models.CheckConstraint(condition=Q(unit_price__gte=0), name="item_price_not_negative"),
        ]

    def __str__(self):
        return f"{self.description} × {self.quantity}"

    def save(self, *args, **kwargs):
        self.line_total = money(self.quantity * self.unit_price)
        super().save(*args, **kwargs)


class Payment(TenantOwnedModel):
    class Method(models.TextChoices):
        CASH = "cash", "Cash"
        CARD = "card", "Card (POS)"
        BANK = "bank_transfer", "Bank transfer"
        BKASH = "bkash", "bKash"
        NAGAD = "nagad", "Nagad"
        SSLCOMMERZ = "sslcommerz", "Online (SSLCommerz)"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    payment_no = models.CharField(max_length=20, unique=True, null=True, blank=True, editable=False)
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="payments")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    method = models.CharField(max_length=20, choices=Method.choices)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.COMPLETED, db_index=True)
    reference = models.CharField(max_length=100, blank=True, help_text="Transaction ID / cheque no. / last 4 card digits")
    paid_at = models.DateTimeField(null=True, blank=True, db_index=True)
    received_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    notes = models.CharField(max_length=255, blank=True)
    # Online gateway (no card data is ever stored; only the gateway's own ids and a trimmed response).
    gateway_tran_id = models.CharField(max_length=64, unique=True, null=True, blank=True)
    gateway_val_id = models.CharField(max_length=100, blank=True)
    gateway_card_type = models.CharField(max_length=50, blank=True)
    gateway_response = models.JSONField(default=dict, blank=True)
    amount_refunded = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    branch = models.ForeignKey("tenancy.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    tenant_parent = "invoice"
    tenant_related = ('branch',)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["method", "-paid_at"]), models.Index(fields=["invoice", "status"])]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="payment_amount_positive"),
            models.CheckConstraint(condition=Q(amount_refunded__gte=0) & Q(amount_refunded__lte=F("amount")), name="payment_refund_range"),
        ]

    def __str__(self):
        return f"{self.payment_no} {self.amount} {self.method}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.payment_no:
            self.payment_no = f"PAY{self.created_at:%y}{self.pk:06d}"
            super().save(update_fields=["payment_no"])

    @property
    def refundable(self) -> Decimal:
        return money(self.amount - self.amount_refunded) if self.status == self.Status.COMPLETED else ZERO


class Refund(TenantOwnedModel):
    refund_no = models.CharField(max_length=20, unique=True, null=True, blank=True, editable=False)
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name="refunds")
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="refunds")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    method = models.CharField(max_length=20, choices=Payment.Method.choices)
    reference = models.CharField(max_length=100, blank=True)
    reason = models.CharField(max_length=255)
    refunded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    tenant_parent = "invoice"
    tenant_related = ('payment',)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="refund_amount_positive")]

    def __str__(self):
        return f"{self.refund_no} {self.amount}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.refund_no:
            self.refund_no = f"RF{self.created_at:%y}{self.pk:06d}"
            super().save(update_fields=["refund_no"])
