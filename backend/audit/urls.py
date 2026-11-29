from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import AuditLogViewSet, LoginHistoryViewSet

router = DefaultRouter()
router.register("audit-logs", AuditLogViewSet, basename="audit-log")
router.register("login-history", LoginHistoryViewSet, basename="login-history")

urlpatterns = [path("", include(router.urls))]
