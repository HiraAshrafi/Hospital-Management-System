from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("doctors", views.DoctorViewSet, basename="app-doctor")
router.register("hospitals", views.HospitalViewSet, basename="app-hospital")
router.register("appointments", views.AppointmentViewSet, basename="app-appointment")
router.register("ambulance/requests", views.AmbulanceRequestViewSet, basename="app-ambulance-request")

urlpatterns = [
    # Account
    path("auth/register/", views.RegisterView.as_view(), name="app-register"),
    path("auth/login/", views.LoginView.as_view(), name="app-login"),
    path("auth/refresh/", views.RefreshView.as_view(), name="app-refresh"),
    path("auth/logout/", views.LogoutView.as_view(), name="app-logout"),
    path("auth/forgot-password/", views.ForgotPasswordView.as_view(), name="app-forgot-password"),
    path("auth/verify-reset-code/", views.VerifyResetCodeView.as_view(), name="app-verify-reset-code"),
    path("auth/reset-password/", views.ResetPasswordView.as_view(), name="app-reset-password"),
    path("auth/change-password/", views.ChangePasswordView.as_view(), name="app-change-password"),
    path("me/", views.MeView.as_view(), name="app-me"),
    path("me/patient/", views.PatientProfileView.as_view(), name="app-me-patient"),
    # Browse
    path("departments/", views.DepartmentListView.as_view(), name="app-departments"),
    path("hospital-requests/", views.MyHospitalRequestsView.as_view(), name="app-hospital-requests"),
    path("ambulance/quote/", views.AmbulanceQuoteView.as_view(), name="app-ambulance-quote"),
    path("", include(router.urls)),
]
