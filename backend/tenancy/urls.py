from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    BranchViewSet, HospitalProfileView, ModuleViewSet, MySubscriptionView, PlanViewSet, PlatformDashboardView,
    SubscriptionInvoiceViewSet, TenantViewSet,
)

platform = DefaultRouter()
platform.register("tenants", TenantViewSet, basename="platform-tenant")
platform.register("plans", PlanViewSet, basename="platform-plan")
platform.register("modules", ModuleViewSet, basename="platform-module")
platform.register("subscription-invoices", SubscriptionInvoiceViewSet, basename="platform-subscription-invoice")

hospital = DefaultRouter()
hospital.register("branches", BranchViewSet, basename="branch")

urlpatterns = [
    path("platform/dashboard/", PlatformDashboardView.as_view(), name="platform-dashboard"),
    path("platform/", include(platform.urls)),
    path("hospital/", HospitalProfileView.as_view(), name="hospital-profile"),
    path("hospital/subscription/", MySubscriptionView.as_view(), name="hospital-subscription"),
    path("", include(hospital.urls)),
]
