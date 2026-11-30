from django.contrib import admin

from .models import Branch, Module, Subscription, SubscriptionInvoice, SubscriptionPlan, Tenant


class BranchInline(admin.TabularInline):
    model = Branch
    extra = 0


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "status", "city", "created_at"]
    list_filter = ["status"]
    search_fields = ["name", "slug"]
    inlines = [BranchInline]


admin.site.register(Module)
admin.site.register(SubscriptionPlan)
admin.site.register(Subscription)
admin.site.register(SubscriptionInvoice)
