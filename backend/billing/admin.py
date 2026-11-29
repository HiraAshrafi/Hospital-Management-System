from django.contrib import admin

from .models import Invoice, InvoiceItem, Payment, Refund, ServiceCharge, TaxRate


class ItemInline(admin.TabularInline):
    model = InvoiceItem
    extra = 0
    readonly_fields = ["category", "description", "quantity", "unit_price", "line_total", "source_type", "source_id", "is_void"]


@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    list_display = ["invoice_no", "patient", "status", "total", "amount_paid", "created_at"]
    list_filter = ["status"]
    search_fields = ["invoice_no", "patient__mrn", "patient__first_name"]
    inlines = [ItemInline]
    readonly_fields = ["subtotal", "discount_amount", "tax_amount", "total", "amount_paid", "amount_refunded", "status"]


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ["payment_no", "invoice", "amount", "method", "status", "paid_at"]
    list_filter = ["method", "status"]
    readonly_fields = [f.name for f in Payment._meta.fields]


admin.site.register(Refund)
admin.site.register(ServiceCharge)
admin.site.register(TaxRate)
