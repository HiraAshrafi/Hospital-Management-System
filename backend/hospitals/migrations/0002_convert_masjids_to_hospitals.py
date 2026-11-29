from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def convert_request_types(apps, schema_editor):
    HospitalRequest = apps.get_model("masjids", "HospitalRequest")
    HospitalRequest.objects.filter(type="claim").update(type="manager")
    HospitalRequest.objects.filter(type="create").update(type="new_hospital")


def restore_request_types(apps, schema_editor):
    HospitalRequest = apps.get_model("masjids", "HospitalRequest")
    HospitalRequest.objects.filter(type="manager").update(type="claim")
    HospitalRequest.objects.filter(type="new_hospital").update(type="create")


class Migration(migrations.Migration):
    dependencies = [
        ("masjids", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RenameModel(old_name="Masjid", new_name="Hospital"),
        migrations.RenameModel(old_name="MasjidClaim", new_name="HospitalRequest"),
        migrations.RenameField(model_name="hospitalrequest", old_name="masjid", new_name="hospital"),
        migrations.RenameField(model_name="hospital", old_name="claimed_by", new_name="manager"),
        migrations.RenameField(model_name="hospital", old_name="claimed_at", new_name="manager_assigned_at"),
        migrations.AlterModelTable(name="hospital", table="hospitals_hospital"),
        migrations.AlterModelTable(name="hospitalrequest", table="hospitals_hospitalrequest"),
        migrations.AlterField(
            model_name="hospital",
            name="name",
            field=models.CharField(max_length=200),
        ),
        migrations.AlterField(
            model_name="hospital",
            name="phone",
            field=models.CharField(blank=True, max_length=30),
        ),
        migrations.AlterField(
            model_name="hospital",
            name="email",
            field=models.EmailField(blank=True, max_length=254),
        ),
        migrations.AlterField(
            model_name="hospital",
            name="is_active",
            field=models.BooleanField(default=True, verbose_name="visible in directory"),
        ),
        migrations.AlterField(
            model_name="hospital",
            name="other_platform",
            field=models.CharField(blank=True, max_length=20),
        ),
        migrations.AlterField(
            model_name="hospital",
            name="manager",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="managed_hospitals",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name="hospital",
            name="created_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="created_hospitals",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name="hospitalrequest",
            name="hospital",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="requests",
                to="masjids.hospital",
            ),
        ),
        migrations.AlterField(
            model_name="hospitalrequest",
            name="user",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="hospital_requests",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name="hospitalrequest",
            name="reviewed_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="reviewed_hospital_requests",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name="hospitalrequest",
            name="type",
            field=models.CharField(
                choices=[("manager", "Manager request"), ("new_hospital", "New hospital")],
                default="manager",
                max_length=20,
            ),
        ),
        migrations.RunPython(convert_request_types, restore_request_types),
        migrations.AddField(
            model_name="hospital",
            name="hospital_type",
            field=models.CharField(
                choices=[
                    ("general", "General"),
                    ("specialty", "Specialty"),
                    ("teaching", "Teaching"),
                    ("children", "Children's"),
                    ("maternity", "Maternity"),
                    ("psychiatric", "Psychiatric"),
                    ("clinic", "Clinic"),
                    ("other", "Other"),
                ],
                default="general",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="hospital",
            name="services",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="hospital",
            name="specialties",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="hospital",
            name="emergency_available",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="hospital",
            name="bed_capacity",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="hospital",
            name="operating_hours",
            field=models.CharField(blank=True, max_length=200),
        ),
    ]
