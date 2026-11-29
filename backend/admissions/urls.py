from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import AdmissionViewSet, BedViewSet, WardViewSet

router = DefaultRouter()
router.register("wards", WardViewSet, basename="ward")
router.register("beds", BedViewSet, basename="bed")
router.register("admissions", AdmissionViewSet, basename="admission")

urlpatterns = [path("", include(router.urls))]
