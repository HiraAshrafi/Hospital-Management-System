"""
PostgreSQL row-level security on every hospital-owned table (defence in depth behind the API scoping).

When a request acts for a hospital, core.tenancy.activate() runs `set_config('app.tenant_id', <id>)` and the database
returns and accepts only that hospital's rows, even if application code forgets a filter. Without a hospital context
(migrations, scheduled jobs, platform staff, the public mobile marketplace) the policy does not restrict.
FORCE makes the policy apply to the table owner too (the application's database role).
"""
from django.db import migrations

# Tables protected by this migration (later modules add their own RLS migrations).
TENANT_MODELS = [
    ("hms", "Department"), ("hms", "Doctor"), ("hms", "DoctorSchedule"), ("hms", "DoctorLeave"), ("hms", "Patient"),
    ("hms", "PatientAllergy"), ("hms", "MedicalCondition"), ("hms", "MedicalHistoryEntry"), ("hms", "PatientDocument"),
    ("hms", "Appointment"),
    ("admissions", "Ward"), ("admissions", "Bed"), ("admissions", "Admission"), ("admissions", "BedAssignment"),
    ("billing", "TaxRate"), ("billing", "ServiceCharge"), ("billing", "Invoice"), ("billing", "InvoiceItem"),
    ("billing", "Payment"), ("billing", "Refund"),
    ("ambulances", "Ambulance"), ("ambulances", "AmbulanceTrip"), ("ambulances", "LocationPing"),
]

POLICY = (
    "coalesce(current_setting('app.tenant_id', true), '') = '' "
    "OR tenant_id = nullif(current_setting('app.tenant_id', true), '')::bigint"
)


def _tables(apps):
    return [apps.get_model(app_label, model)._meta.db_table for app_label, model in TENANT_MODELS]


def enable(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    for table in _tables(apps):
        q = schema_editor.quote_name(table)
        schema_editor.execute(f"ALTER TABLE {q} ENABLE ROW LEVEL SECURITY")
        schema_editor.execute(f"ALTER TABLE {q} FORCE ROW LEVEL SECURITY")
        schema_editor.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {q}")
        schema_editor.execute(f"CREATE POLICY tenant_isolation ON {q} USING ({POLICY}) WITH CHECK ({POLICY})")


def disable(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    for table in _tables(apps):
        q = schema_editor.quote_name(table)
        schema_editor.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {q}")
        schema_editor.execute(f"ALTER TABLE {q} NO FORCE ROW LEVEL SECURITY")
        schema_editor.execute(f"ALTER TABLE {q} DISABLE ROW LEVEL SECURITY")


class Migration(migrations.Migration):
    dependencies = [
        ("tenancy", "0002_backfill_default_tenant"),
        ("hms", "0008_tenant_required"),
        ("admissions", "0003_tenant_required"),
        ("billing", "0003_tenant_required"),
        ("ambulances", "0004_tenant_required"),
    ]
    operations = [migrations.RunPython(enable, disable)]
