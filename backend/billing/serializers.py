from rest_framework import serializers

from hms.serializers import PatientMiniSerializer

from .models import Invoice, InvoiceItem, Payment, Refund, ServiceCharge, TaxRate


class TaxRateSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaxRate
        fields = ["id", "name", "percent", "is_default", "is_active"]

    def validate_percent(self, value):
        if not 0 <= value <= 100:
            raise serializers.ValidationError("Percent must be between 0 and 100.")
        return value


class ServiceChargeSerializer(serializers.ModelSerializer):
    category_label = serializers.CharField(source="get_category_display", read_only=True)

    class Meta:
        model = ServiceCharge
        fields = ["id", "code", "name", "category", "category_label", "price", "taxable", "is_active", "created_at", "updated_at"]
        read_only_fields = ["created_at", "updated_at"]

    def validate_price(self, value):
        if value < 0:
            raise serializers.ValidationError("Price can't be negative.")
        return value


class InvoiceItemSerializer(serializers.ModelSerializer):
    category_label = serializers.CharField(source="get_category_display", read_only=True)

    class Meta:
        model = InvoiceItem
        fields = ["id", "category", "category_label", "description", "quantity", "unit_price", "taxable", "line_total",
                  "source_type", "source_id", "is_void"]
        read_only_fields = fields


class RefundSerializer(serializers.ModelSerializer):
    method_label = serializers.CharField(source="get_method_display", read_only=True)
    refunded_by_name = serializers.CharField(source="refunded_by.full_name", read_only=True, default="")
    payment_no = serializers.CharField(source="payment.payment_no", read_only=True)
    invoice_no = serializers.CharField(source="invoice.invoice_no", read_only=True)
    patient_name = serializers.CharField(source="invoice.patient.full_name", read_only=True)

    class Meta:
        model = Refund
        fields = ["id", "refund_no", "payment", "payment_no", "invoice", "invoice_no", "patient_name", "amount", "method",
                  "method_label", "reference", "reason", "refunded_by_name", "created_at"]
        read_only_fields = fields


class PaymentSerializer(serializers.ModelSerializer):
    method_label = serializers.CharField(source="get_method_display", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    received_by_name = serializers.CharField(source="received_by.full_name", read_only=True, default="")
    invoice_no = serializers.CharField(source="invoice.invoice_no", read_only=True)
    patient_name = serializers.CharField(source="invoice.patient.full_name", read_only=True)
    patient_mrn = serializers.CharField(source="invoice.patient.mrn", read_only=True)
    refundable = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)

    class Meta:
        model = Payment
        fields = ["id", "payment_no", "invoice", "invoice_no", "patient_name", "patient_mrn", "amount", "method", "method_label",
                  "status", "status_label", "reference", "paid_at", "received_by_name", "notes", "gateway_card_type",
                  "amount_refunded", "refundable", "created_at"]
        read_only_fields = fields


class InvoiceListSerializer(serializers.ModelSerializer):
    patient_info = PatientMiniSerializer(source="patient", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    balance = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    net_paid = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    item_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Invoice
        fields = ["id", "invoice_no", "patient", "patient_info", "admission", "status", "status_label", "issued_at", "due_date",
                  "subtotal", "discount_amount", "tax_amount", "total", "amount_paid", "amount_refunded", "net_paid", "balance",
                  "item_count", "created_at"]
        read_only_fields = fields


class InvoiceSerializer(InvoiceListSerializer):
    items = serializers.SerializerMethodField()
    payments = PaymentSerializer(many=True, read_only=True)
    refunds = RefundSerializer(many=True, read_only=True)
    is_locked = serializers.BooleanField(read_only=True)
    discount_by_name = serializers.CharField(source="discount_by.full_name", read_only=True, default="")
    created_by_name = serializers.CharField(source="created_by.full_name", read_only=True, default="")
    admission_no = serializers.CharField(source="admission.admission_no", read_only=True, default="")
    patient_details = serializers.SerializerMethodField()

    class Meta(InvoiceListSerializer.Meta):
        fields = InvoiceListSerializer.Meta.fields + [
            "items", "payments", "refunds", "is_locked", "discount_type", "discount_value", "discount_reason",
            "discount_by_name", "tax_rate", "tax_percent", "notes", "cancel_reason", "created_by_name", "admission_no",
            "patient_details",
        ]
        read_only_fields = fields

    def get_items(self, obj) -> list:
        return InvoiceItemSerializer(obj.items.filter(is_void=obj.status == Invoice.Status.CANCELLED), many=True).data

    def get_patient_details(self, obj) -> dict:
        p = obj.patient
        return {"phone": p.phone, "email": p.email, "address": ", ".join(filter(None, [p.address, p.city]))}


class SourceRefSerializer(serializers.Serializer):
    source_type = serializers.CharField(max_length=30)
    source_id = serializers.IntegerField(min_value=1)


class CustomItemSerializer(serializers.Serializer):
    service = serializers.IntegerField(required=False, allow_null=True)
    category = serializers.ChoiceField(choices=ServiceCharge.Category.choices, required=False)
    description = serializers.CharField(max_length=255, required=False, allow_blank=True)
    quantity = serializers.DecimalField(max_digits=10, decimal_places=2, required=False, min_value=0)
    unit_price = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, min_value=0)
    taxable = serializers.BooleanField(required=False)


class InvoiceCreateSerializer(serializers.Serializer):
    patient = serializers.IntegerField()
    sources = SourceRefSerializer(many=True, required=False)
    items = CustomItemSerializer(many=True, required=False)
    notes = serializers.CharField(required=False, allow_blank=True)
    due_date = serializers.DateField(required=False, allow_null=True)
    issue = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        if not attrs.get("sources") and not attrs.get("items"):
            raise serializers.ValidationError({"items": "Add at least one item."})
        return attrs


class AddItemsSerializer(serializers.Serializer):
    sources = SourceRefSerializer(many=True, required=False)
    items = CustomItemSerializer(many=True, required=False)


class PaySerializer(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    method = serializers.ChoiceField(choices=Payment.Method.choices)
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True)
    notes = serializers.CharField(max_length=255, required=False, allow_blank=True)


class RefundCreateSerializer(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    reason = serializers.CharField(max_length=255)
    method = serializers.ChoiceField(choices=Payment.Method.choices, required=False)
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True)
