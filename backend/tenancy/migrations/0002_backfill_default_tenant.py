"""
Move data that existed before multi-tenancy into a first hospital ("AshrafiTech Demo Hospital", branch "Main Branch").
Runs only when such data exists, so a fresh installation starts with no hospitals.
"""
from django.db import migrations

TENANT_MODELS = [
    ("hms", "Department"), ("hms", "Doctor"), ("hms", "DoctorSchedule"), ("hms", "DoctorLeave"), ("hms", "Patient"),
    ("hms", "PatientAllergy"), ("hms", "MedicalCondition"), ("hms", "MedicalHistoryEntry"), ("hms", "PatientDocument"),
    ("hms", "Appointment"),
    ("admissions", "Ward"), ("admissions", "Bed"), ("admissions", "Admission"), ("admissions", "BedAssignment"),
    ("billing", "TaxRate"), ("billing", "ServiceCharge"), ("billing", "Invoice"), ("billing", "InvoiceItem"),
    ("billing", "Payment"), ("billing", "Refund"),
    ("ambulances", "Ambulance"), ("ambulances", "AmbulanceTrip"), ("ambulances", "LocationPing"),
]
BRANCH_MODELS = [
    ("hms", "DoctorSchedule"), ("hms", "Appointment"), ("admissions", "Ward"), ("admissions", "Admission"),
    ("billing", "Invoice"), ("billing", "Payment"), ("ambulances", "Ambulance"),
]
PROFILE_FIELDS = ["date_of_birth", "blood_group", "address", "city", "emergency_contact_name", "emergency_contact_phone",
                  "allergies", "medical_notes"]


def forwards(apps, schema_editor):
    Tenant = apps.get_model("tenancy", "Tenant")
    Branch = apps.get_model("tenancy", "Branch")
    User = apps.get_model("accounts", "User")
    Role = apps.get_model("accounts", "Role")
    Permission = apps.get_model("accounts", "Permission")
    Patient = apps.get_model("hms", "Patient")

    staff_without_tenant = User.objects.filter(is_staff=True, is_superuser=False, tenant__isnull=True).exclude(role__code="super_admin")
    has_data = any(apps.get_model(a, m).objects.filter(tenant__isnull=True).exists() for a, m in TENANT_MODELS)
    if has_data or staff_without_tenant.exists():
        tenant, _ = Tenant.objects.get_or_create(slug="demo", defaults={
            "name": "AshrafiTech Demo Hospital", "legal_name": "AshrafiTech Demo Hospital", "city": "Dhaka",
        })
        branch, _ = Branch.objects.get_or_create(tenant=tenant, code="MAIN", defaults={"name": "Main Branch", "is_main": True, "city": "Dhaka"})
        for app_label, model in TENANT_MODELS:
            apps.get_model(app_label, model).objects.filter(tenant__isnull=True).update(tenant=tenant)
        for app_label, model in BRANCH_MODELS:
            apps.get_model(app_label, model).objects.filter(branch__isnull=True).update(branch=branch)
        staff_without_tenant.update(tenant=tenant)
        apps.get_model("audit", "AuditLog").objects.filter(tenant__isnull=True).exclude(user__tenant__isnull=True).update(tenant=tenant)

    # Mobile-app users: their health profile now lives on the account (copied from their patient record).
    for patient in Patient.objects.exclude(user=None).select_related("user"):
        user, changed = patient.user, []
        for field in PROFILE_FIELDS:
            value = getattr(patient, field)
            if value and not getattr(user, field):
                setattr(user, field, value)
                changed.append(field)
        if changed:
            user.save(update_fields=changed)

    # Hospital admins manage their own hospital's custom roles.
    admin_role = Role.objects.filter(code="hospital_admin", tenant__isnull=True).first()
    manage = Permission.objects.filter(code="roles.manage").first()
    if admin_role and manage:
        admin_role.permissions.add(manage)


class Migration(migrations.Migration):
    dependencies = [
        ("tenancy", "0001_initial"),
        ("accounts", "0003_role_tenant_staffprofile_branch_user_address_and_more"),
        ("hms", "0007_appointment_branch_appointment_tenant_and_more"),
        ("admissions", "0002_admission_branch_admission_tenant_bed_tenant_and_more"),
        ("billing", "0002_remove_taxrate_one_default_tax_rate_invoice_branch_and_more"),
        ("ambulances", "0003_ambulance_branch_ambulance_tenant_and_more"),
        ("audit", "0002_auditlog_tenant_loginhistory_tenant"),
    ]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
