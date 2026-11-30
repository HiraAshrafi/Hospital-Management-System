"""
Module catalog and default plans, synced into the database after every migrate (like the RBAC catalog).
Existing plans keep any changes the platform made to price or modules; only missing rows are created.
"""
from decimal import Decimal

from django.db import transaction

# code, name, description, category, is_core, monthly price (BDT)
MODULES = [
    ("core", "Core", "Dashboard, patients, doctors, departments, billing, staff, roles, settings, audit log", "core", True, 0),
    ("opd", "OPD & Appointments", "Online/offline booking, schedules, chambers, queue, reminders", "clinical", False, 2000),
    ("ipd", "IPD & Bed Management", "Admissions, wards, cabins, ICU, bed board, transfers, discharge", "clinical", False, 3000),
    ("ehr", "EHR / EMR", "Medical history, allergies, conditions, documents, lab and prescription history", "clinical", False, 1500),
    ("prescription", "Smart Prescription", "Digital prescriptions, templates, medicine database, interaction alerts", "clinical", False, 1500),
    ("pharmacy", "Pharmacy", "POS, barcode, batches, expiry, stock alerts, suppliers, purchases", "operations", False, 3000),
    ("laboratory", "Laboratory & Radiology", "Test catalog, samples, results, verified reports, imaging", "clinical", False, 3000),
    ("ambulance", "Ambulance", "Fleet, GPS tracking, dispatch, fares", "operations", False, 1500),
    ("erp", "Hospital ERP", "Accounting, expenses, HR, payroll, attendance, inventory, assets", "finance", False, 4000),
    ("ot_bloodbank", "OT & Blood Bank", "Operation theater scheduling, surgery records, blood donors and stock", "clinical", False, 2500),
    ("ai", "AI Intelligence Center", "AI assistants, report summaries, forecasting, anomaly detection", "ai", False, 5000),
]

# code, name, description, monthly, yearly, modules, max users, max branches, AI tokens/month
PLANS = [
    ("starter", "Starter", "Small clinics: appointments and patient records", 5000, 50000,
     ["core", "opd", "ehr"], 10, 1, 0),
    ("professional", "Professional", "Hospitals: inpatient care, pharmacy and laboratory", 15000, 150000,
     ["core", "opd", "ipd", "ehr", "prescription", "pharmacy", "laboratory", "ambulance"], 50, 3, 200_000),
    ("enterprise", "Enterprise", "Hospital groups: every module, multiple branches, AI", 40000, 400000,
     [m[0] for m in MODULES], None, None, 2_000_000),
    ("custom", "Custom", "Pick modules and limits per hospital", 0, 0, ["core"], None, None, 0),
]

ALWAYS_ON = {m[0] for m in MODULES if m[4]}


def sync_catalog(**kwargs):
    from .models import Module, SubscriptionPlan

    with transaction.atomic():
        by_code = {}
        for i, (code, name, desc, category, core, monthly) in enumerate(MODULES):
            module, _ = Module.objects.update_or_create(code=code, defaults={
                "name": name, "description": desc, "category": category, "is_core": core, "sort_order": i,
            })
            if module.price_monthly == 0 and monthly:
                Module.objects.filter(pk=module.pk).update(price_monthly=Decimal(monthly), price_yearly=Decimal(monthly * 10))
            by_code[code] = module
        for i, (code, name, desc, monthly, yearly, modules, users, branches, tokens) in enumerate(PLANS):
            plan, created = SubscriptionPlan.objects.get_or_create(code=code, defaults={
                "name": name, "description": desc, "price_monthly": Decimal(monthly), "price_yearly": Decimal(yearly),
                "max_users": users, "max_branches": branches, "ai_tokens_monthly": tokens, "sort_order": i,
            })
            if created:
                plan.modules.set([by_code[c] for c in modules])
