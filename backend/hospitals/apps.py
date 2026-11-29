from django.apps import AppConfig


class HospitalsConfig(AppConfig):
    name = "hospitals"
    # Keep the migration label stable so existing masjid databases migrate in place.
    label = "masjids"
    verbose_name = "Hospitals"
