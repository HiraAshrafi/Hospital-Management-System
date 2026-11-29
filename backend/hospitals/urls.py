from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import HospitalRequestViewSet, HospitalViewSet

router = DefaultRouter()
router.register("hospitals", HospitalViewSet, basename="hospital")
router.register("hospital-requests", HospitalRequestViewSet, basename="hospital-request")

urlpatterns = [
    path("", include(router.urls)),
]
