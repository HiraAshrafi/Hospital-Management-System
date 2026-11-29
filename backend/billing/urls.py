from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    InvoiceViewSet, PaymentViewSet, RefundViewSet, ServiceChargeViewSet, SSLCommerzIPNView, SSLCommerzReturnView,
    TaxRateViewSet,
)

router = DefaultRouter()
router.register("invoices", InvoiceViewSet, basename="invoice")
router.register("payments", PaymentViewSet, basename="payment")
router.register("refunds", RefundViewSet, basename="refund")
router.register("service-charges", ServiceChargeViewSet, basename="service-charge")
router.register("tax-rates", TaxRateViewSet, basename="tax-rate")

urlpatterns = [
    path("payments/sslcommerz/ipn/", SSLCommerzIPNView.as_view(), name="sslcommerz-ipn"),
    path("payments/sslcommerz/return/<str:result>/", SSLCommerzReturnView.as_view(), name="sslcommerz-return"),
    path("", include(router.urls)),
]
