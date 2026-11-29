from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import AmbulanceViewSet, DriversView, LiveView, QuoteView, TrackingPingView, TripViewSet

router = DefaultRouter()
router.register("ambulances", AmbulanceViewSet, basename="ambulance")
router.register("ambulance-trips", TripViewSet, basename="ambulance-trip")

urlpatterns = [
    # Listed before the router so "live" / "quote" aren't read as an ambulance id.
    path("ambulances/live/", LiveView.as_view(), name="ambulance-live"),
    path("ambulances/quote/", QuoteView.as_view(), name="ambulance-quote"),
    path("ambulances/drivers/", DriversView.as_view(), name="ambulance-drivers"),
    path("tracking/ping/", TrackingPingView.as_view(), name="tracking-ping"),
    path("", include(router.urls)),
]
