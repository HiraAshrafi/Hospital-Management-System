from datetime import timedelta

from django.db.models import Count, Q
from django.db.models.functions import TruncMonth
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import User
from accounts.serializers import UserSerializer
from hms.stats import hospital_stats
from hospitals.models import Hospital, HospitalRequest
from hospitals.serializers import HospitalRequestSerializer


@extend_schema(summary="Dashboard numbers", responses=OpenApiTypes.OBJECT)
class DashboardStatsView(APIView):
    rbac_perms = {"read": "dashboard.view"}
    def get(self, request):
        now = timezone.now()
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        app_users = User.objects.filter(is_staff=False)

        six_months_ago = (month_start - timedelta(days=150)).replace(day=1)
        signups = (
            app_users.filter(date_joined__gte=six_months_ago)
            .annotate(month=TruncMonth("date_joined"))
            .values("month")
            .annotate(count=Count("id"))
            .order_by("month")
        )
        by_month = {row["month"].strftime("%Y-%m"): row["count"] for row in signups}
        months, cursor = [], six_months_ago
        while cursor <= now:
            key = cursor.strftime("%Y-%m")
            months.append({"month": key, "label": cursor.strftime("%b"), "count": by_month.get(key, 0)})
            cursor = (cursor + timedelta(days=32)).replace(day=1)

        hospitals = Hospital.objects.aggregate(
            total=Count("id"),
            managed=Count("id", filter=Q(manager__isnull=False)),
            hidden=Count("id", filter=Q(is_active=False)),
        )
        pending_requests = HospitalRequest.objects.filter(
            status=HospitalRequest.Status.PENDING
        ).select_related("hospital", "user")

        return Response({
            **hospital_stats(request),
            "total_users": app_users.count(),
            "active_users": app_users.filter(is_active=True).count(),
            "blocked_users": app_users.filter(is_active=False).count(),
            "new_users_this_month": app_users.filter(date_joined__gte=month_start).count(),
            "signups_by_month": months,
            "recent_users": UserSerializer(app_users[:5], many=True, context={"request": request}).data,
            "total_hospitals": hospitals["total"],
            "managed_hospitals": hospitals["managed"],
            "unmanaged_hospitals": hospitals["total"] - hospitals["managed"],
            "inactive_hospitals": hospitals["hidden"],
            "pending_requests": pending_requests.count(),
            "recent_requests": HospitalRequestSerializer(
                pending_requests[:5], many=True, context={"request": request}
            ).data,
        })
