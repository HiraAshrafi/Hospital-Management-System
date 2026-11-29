import re

from django.db import migrations

ALL_DAYS = ["sat", "sun", "mon", "tue", "wed", "thu", "fri"]


def forwards(apps, schema_editor):
    Doctor = apps.get_model("hms", "Doctor")
    DoctorSchedule = apps.get_model("hms", "DoctorSchedule")
    Patient = apps.get_model("hms", "Patient")
    PatientAllergy = apps.get_model("hms", "PatientAllergy")

    # Weekly schedule from the old "working days + one shift" fields (empty days meant "every day").
    rows = []
    for d in Doctor.objects.exclude(shift_start=None).exclude(shift_end=None):
        if d.shift_end <= d.shift_start:
            continue
        for day in (d.available_days or ALL_DAYS):
            rows.append(DoctorSchedule(doctor_id=d.pk, weekday=day, start_time=d.shift_start, end_time=d.shift_end))
    DoctorSchedule.objects.bulk_create(rows, ignore_conflicts=True)

    # Structured allergies from the free-text field (the text itself is kept).
    allergies = []
    for p in Patient.objects.exclude(allergies=""):
        for item in re.split(r"[,;\n]+", p.allergies):
            name = item.strip()[:120]
            if name:
                allergies.append(PatientAllergy(patient_id=p.pk, allergen=name, notes="Imported from patient record"))
    PatientAllergy.objects.bulk_create(allergies, ignore_conflicts=True)


class Migration(migrations.Migration):
    dependencies = [("hms", "0005_doctorleave_doctorschedule_medicalcondition_and_more")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
