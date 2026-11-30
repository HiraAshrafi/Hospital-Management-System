from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularRedocView, SpectacularSwaggerView

urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("api/", include("accounts.urls")),
    path("api/", include("tenancy.urls")),
    path("api/", include("hospitals.urls")),
    path("api/", include("hms.urls")),
    path("api/", include("ambulances.urls")),
    path("api/", include("admissions.urls")),
    path("api/", include("billing.urls")),
    path("api/", include("audit.urls")),
    path("api/", include("notifications.urls")),
    path("api/dashboard/", include("dashboard.urls")),
    path("api/app/", include("app_api.urls")),
    # API docs
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/schema/mobile/", SpectacularAPIView.as_view(custom_settings={
        "TITLE": "Hospital Management System — Mobile App API",
        "PREPROCESSING_HOOKS": ["app_api.schema.mobile_only"],
    }), name="schema-mobile"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
    path("api/docs/mobile/", SpectacularSwaggerView.as_view(url_name="schema-mobile"), name="docs-mobile"),
    path("api/redoc/", SpectacularRedocView.as_view(url_name="schema"), name="redoc"),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
