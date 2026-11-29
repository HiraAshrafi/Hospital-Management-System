from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .map import MapPointsView
from .views import (
    AppointmentViewSet, DepartmentViewSet, DoctorLeaveViewSet, DoctorViewSet, MedicalConditionViewSet,
    MedicalHistoryViewSet, PatientAllergyViewSet, PatientDocumentViewSet, PatientViewSet,
)

router = DefaultRouter()
router.register("departments", DepartmentViewSet, basename="department")
router.register("doctors", DoctorViewSet, basename="doctor")
router.register("patients", PatientViewSet, basename="patient")
router.register("appointments", AppointmentViewSet, basename="appointment")
router.register("doctor-leaves", DoctorLeaveViewSet, basename="doctor-leave")
router.register("patient-allergies", PatientAllergyViewSet, basename="patient-allergy")
router.register("medical-conditions", MedicalConditionViewSet, basename="medical-condition")
router.register("medical-history", MedicalHistoryViewSet, basename="medical-history")
router.register("patient-documents", PatientDocumentViewSet, basename="patient-document")

urlpatterns = [
    path("map/", MapPointsView.as_view(), name="map-points"),
    path("", include(router.urls)),
]
