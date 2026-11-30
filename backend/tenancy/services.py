"""Hospital onboarding, subscriptions and licence limits."""
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify
from rest_framework.exceptions import ValidationError

from .models import Branch, Module, Subscription, SubscriptionInvoice, SubscriptionPlan, Tenant

DEFAULT_TAX_RATES = [("No VAT", Decimal("0"), True), ("VAT 5%", Decimal("5"), False), ("VAT 15%", Decimal("15"), False)]


def period_end(start, cycle):
    if cycle == Subscription.Cycle.YEARLY:
        try:
            return start.replace(year=start.year + 1) - timedelta(days=1)
        except ValueError:  # 29 Feb
            return start.replace(year=start.year + 1, day=28) - timedelta(days=1)
    month = start.month % 12 + 1
    year = start.year + (start.month // 12)
    day = min(start.day, 28)
    return start.replace(year=year, month=month, day=day) - timedelta(days=1)


def unique_slug(name):
    base = slugify(name)[:50] or "hospital"
    slug, i = base, 2
    while Tenant.objects.filter(slug=slug).exists():
        slug, i = f"{base}-{i}", i + 1
    return slug


@transaction.atomic
def start_subscription(tenant, plan, *, cycle=Subscription.Cycle.MONTHLY, status=Subscription.Status.ACTIVE,
                       starts_on=None, price=None, modules=None, invoice=True):
    """End any live subscription and start a new one (modules default to the plan's)."""
    starts_on = starts_on or timezone.localdate()
    Subscription.objects.filter(tenant=tenant, status__in=Subscription.LIVE).update(status=Subscription.Status.CANCELLED)
    if price is None:
        price = plan.price_yearly if cycle == Subscription.Cycle.YEARLY else plan.price_monthly
    sub = Subscription.objects.create(tenant=tenant, plan=plan, cycle=cycle, status=status, starts_on=starts_on,
                                      ends_on=period_end(starts_on, cycle), price=price)
    sub.modules.set(modules if modules is not None else plan.modules.all())
    if invoice and price > 0 and status != Subscription.Status.TRIAL:
        SubscriptionInvoice.objects.create(tenant=tenant, subscription=sub, period_start=sub.starts_on, period_end=sub.ends_on,
                                           amount=price, due_date=sub.starts_on + timedelta(days=7))
    return sub


@transaction.atomic
def renew(subscription):
    """Start the next period of the same plan (used by auto-renewal and manual renewal)."""
    start = subscription.ends_on + timedelta(days=1)
    subscription.starts_on, subscription.ends_on = start, period_end(start, subscription.cycle)
    subscription.status = Subscription.Status.ACTIVE
    subscription.save(update_fields=["starts_on", "ends_on", "status", "updated_at"])
    if subscription.price > 0:
        SubscriptionInvoice.objects.create(tenant=subscription.tenant, subscription=subscription, period_start=start,
                                           period_end=subscription.ends_on, amount=subscription.price,
                                           due_date=start + timedelta(days=7))
    return subscription


@transaction.atomic
def create_hospital(*, name, plan, cycle="monthly", trial_days=0, created_by=None, branch_name="Main Branch", **fields):
    """Register a hospital with its main branch, starter VAT rates and a subscription."""
    from billing.models import TaxRate

    tenant = Tenant.objects.create(name=name, slug=fields.pop("slug", None) or unique_slug(name), created_by=created_by, **fields)
    Branch.objects.create(tenant=tenant, name=branch_name, code="MAIN", is_main=True, city=tenant.city,
                          address=tenant.address, phone=tenant.phone, email=tenant.email)
    for tax_name, percent, default in DEFAULT_TAX_RATES:
        TaxRate.objects.create(tenant=tenant, name=tax_name, percent=percent, is_default=default)
    if trial_days:
        sub = start_subscription(tenant, plan, cycle=cycle, status=Subscription.Status.TRIAL, invoice=False)
        sub.ends_on = timezone.localdate() + timedelta(days=trial_days - 1)
        sub.save(update_fields=["ends_on"])
    else:
        start_subscription(tenant, plan, cycle=cycle)
    return tenant


def expire_overdue():
    """Daily job: renew auto-renewing subscriptions, expire the rest. Returns (renewed, expired)."""
    today = timezone.localdate()
    renewed = expired = 0
    for sub in Subscription.objects.filter(status__in=Subscription.LIVE, ends_on__lt=today).select_related("tenant"):
        if sub.auto_renew and sub.status != Subscription.Status.TRIAL and sub.tenant.is_active:
            renew(sub)
            renewed += 1
        else:
            sub.status = Subscription.Status.EXPIRED
            sub.save(update_fields=["status", "updated_at"])
            expired += 1
    return renewed, expired


def check_user_limit(tenant):
    from accounts.models import User
    from core.tenancy import current_subscription

    sub = current_subscription(tenant)
    limit = sub.limit("max_users") if sub else 0
    if limit is not None and User.objects.filter(tenant=tenant, is_active=True, is_staff=True).count() >= limit:
        raise ValidationError({"detail": f"Your plan allows {limit} active staff accounts. Upgrade the plan or deactivate an account."})


def check_branch_limit(tenant):
    from core.tenancy import current_subscription

    sub = current_subscription(tenant)
    limit = sub.limit("max_branches") if sub else 1
    if limit is not None and Branch.objects.filter(tenant=tenant, is_active=True).count() >= limit:
        raise ValidationError({"detail": f"Your plan allows {limit} branch(es). Upgrade the plan to add more."})


def plan_for(code):
    plan = SubscriptionPlan.objects.filter(code=code).first()
    if plan is None:
        raise ValidationError({"plan": "Unknown plan."})
    return plan


def all_modules():
    return Module.objects.all()
