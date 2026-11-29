"""Doctor performance and department analytics, computed from appointments in a date range."""
from datetime import timedelta

from django.db.models import Count, DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce, TruncMonth
from django.utils import timezone

from .models import Appointment, Department, Doctor

S = Appointment.Status
PERIODS = {"7d": 7, "30d": 30, "90d": 90, "365d": 365}


def period_range(request):
    """(start, end, key) from ?period=7d|30d|90d|365d or ?date_from/&date_to (inclusive)."""
    from datetime import date

    today = timezone.localdate()
    params = request.query_params
    try:
        if params.get("date_from"):
            start = date.fromisoformat(params["date_from"])
            end = date.fromisoformat(params.get("date_to") or today.isoformat())
            return start, end, "custom"
    except ValueError:
        pass
    key = params.get("period", "30d")
    days = PERIODS.get(key, 30)
    return today - timedelta(days=days - 1), today, key if key in PERIODS else "30d"


def _counts():
    zero = Value(0, output_field=DecimalField(max_digits=12, decimal_places=2))
    return {
        "total": Count("id"),
        "completed": Count("id", filter=Q(status=S.COMPLETED)),
        "cancelled": Count("id", filter=Q(status=S.CANCELLED)),
        "no_show": Count("id", filter=Q(status=S.NO_SHOW)),
        "scheduled": Count("id", filter=Q(status=S.SCHEDULED)),
        "revenue": Coalesce(Sum("fee", filter=Q(status=S.COMPLETED)), zero),
        "patients": Count("patient", distinct=True),
    }


def _rates(row):
    finished = row["completed"] + row["no_show"] + row["cancelled"]
    row["completion_rate"] = round(100 * row["completed"] / finished, 1) if finished else None
    row["no_show_rate"] = round(100 * row["no_show"] / finished, 1) if finished else None
    row["revenue"] = float(row["revenue"] or 0)
    return row


def _monthly(qs):
    rows = (
        qs.annotate(month=TruncMonth("date")).values("month")
        .annotate(total=Count("id"), completed=Count("id", filter=Q(status=S.COMPLETED)),
                  revenue=Coalesce(Sum("fee", filter=Q(status=S.COMPLETED)), Value(0, output_field=DecimalField())))
        .order_by("month")
    )
    return [{"month": r["month"].strftime("%Y-%m"), "label": r["month"].strftime("%b %Y"), "total": r["total"],
             "completed": r["completed"], "revenue": float(r["revenue"])} for r in rows]


def doctor_performance(doctor, start, end):
    qs = Appointment.objects.filter(doctor=doctor, date__gte=start, date__lte=end)
    row = _rates(qs.aggregate(**_counts()))
    days = max(1, (min(end, timezone.localdate()) - start).days + 1)
    row["avg_per_day"] = round(row["completed"] / days, 2)
    row["by_type"] = list(qs.values("type").annotate(count=Count("id")).order_by("-count"))
    row["monthly"] = _monthly(Appointment.objects.filter(doctor=doctor, date__gte=end - timedelta(days=364), date__lte=end))
    row["upcoming"] = Appointment.objects.filter(doctor=doctor, status=S.SCHEDULED, date__gte=timezone.localdate()).count()
    return row


def doctors_table(start, end, department=None):
    qs = Doctor.objects.select_related("department")
    if department:
        qs = qs.filter(department=department)
    window = Q(appointments__date__gte=start, appointments__date__lte=end)
    zero = Value(0, output_field=DecimalField(max_digits=12, decimal_places=2))
    rows = qs.annotate(
        total=Count("appointments", filter=window, distinct=True),
        completed=Count("appointments", filter=window & Q(appointments__status=S.COMPLETED), distinct=True),
        cancelled=Count("appointments", filter=window & Q(appointments__status=S.CANCELLED), distinct=True),
        no_show=Count("appointments", filter=window & Q(appointments__status=S.NO_SHOW), distinct=True),
        scheduled=Count("appointments", filter=window & Q(appointments__status=S.SCHEDULED), distinct=True),
        revenue=Coalesce(Sum("appointments__fee", filter=window & Q(appointments__status=S.COMPLETED)), zero),
        patients=Count("appointments__patient", filter=window, distinct=True),
    ).order_by("-completed", "first_name")
    return [
        _rates({"id": d.pk, "full_name": d.full_name, "specialization": d.specialization,
                "department_name": d.department.name if d.department else "", "is_active": d.is_active,
                "total": d.total, "completed": d.completed, "cancelled": d.cancelled, "no_show": d.no_show,
                "scheduled": d.scheduled, "revenue": d.revenue, "patients": d.patients})
        for d in rows
    ]


def department_analytics(start, end, department=None):
    qs = Department.objects.all()
    if department is not None:
        qs = qs.filter(pk=department.pk)
    window = Q(doctors__appointments__date__gte=start, doctors__appointments__date__lte=end)
    zero = Value(0, output_field=DecimalField(max_digits=12, decimal_places=2))
    rows = qs.annotate(
        doctor_total=Count("doctors", filter=Q(doctors__deleted_at__isnull=True), distinct=True),
        total=Count("doctors__appointments", filter=window, distinct=True),
        completed=Count("doctors__appointments", filter=window & Q(doctors__appointments__status=S.COMPLETED), distinct=True),
        cancelled=Count("doctors__appointments", filter=window & Q(doctors__appointments__status=S.CANCELLED), distinct=True),
        no_show=Count("doctors__appointments", filter=window & Q(doctors__appointments__status=S.NO_SHOW), distinct=True),
        scheduled=Count("doctors__appointments", filter=window & Q(doctors__appointments__status=S.SCHEDULED), distinct=True),
        revenue=Coalesce(Sum("doctors__appointments__fee", filter=window & Q(doctors__appointments__status=S.COMPLETED)), zero),
        patients=Count("doctors__appointments__patient", filter=window, distinct=True),
    ).order_by("-completed", "name")
    out = []
    for d in rows:
        row = _rates({"id": d.pk, "name": d.name, "is_active": d.is_active, "doctors": d.doctor_total,
                      "total": d.total, "completed": d.completed, "cancelled": d.cancelled, "no_show": d.no_show,
                      "scheduled": d.scheduled, "revenue": d.revenue, "patients": d.patients})
        if department is not None:
            appts = Appointment.objects.filter(doctor__department=d)
            row["monthly"] = _monthly(appts.filter(date__gte=end - timedelta(days=364), date__lte=end))
            row["doctors_table"] = doctors_table(start, end, department=d)
        out.append(row)
    return out
