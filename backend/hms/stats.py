"""Numbers for the hospital dashboard."""
from datetime import datetime, time, timedelta

from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from .models import WEEKDAY_BY_INDEX, Appointment, Department, Doctor, Patient
from .serializers import AppointmentSerializer

S = Appointment.Status


def _month_start(day):
    return day.replace(day=1)


def _prev_month_start(day):
    return (_month_start(day) - timedelta(days=1)).replace(day=1)


def start_of(day):
    return timezone.make_aware(datetime.combine(day, time.min))


def hospital_stats(request):
    today = timezone.localdate()
    this_month = _month_start(today)
    last_month = _prev_month_start(today)
    # Month-to-date is compared with the same days of last month, not the whole of last month.
    prev_period_end = min(last_month + timedelta(days=(today - this_month).days + 1), this_month)
    weekday = WEEKDAY_BY_INDEX[today.weekday()]

    appts = Appointment.objects.all()
    visits = appts.exclude(status=S.CANCELLED)

    # Today --------------------------------------------------------------------
    today_counts = appts.filter(date=today).aggregate(
        total=Count("id"),
        completed=Count("id", filter=Q(status=S.COMPLETED)),
        waiting=Count("id", filter=Q(status=S.SCHEDULED)),
        cancelled=Count("id", filter=Q(status__in=[S.CANCELLED, S.NO_SHOW])),
    )

    # Month-over-month KPIs -----------------------------------------------------
    def month_range(qs, field, start, end=None):
        qs = qs.filter(**{f"{field}__gte": start})
        return qs.filter(**{f"{field}__lt": end}) if end else qs

    patients = Patient.objects.all()
    revenue = appts.filter(status=S.COMPLETED)

    def money(qs):
        return float(qs.aggregate(total=Sum("fee"))["total"] or 0)

    # Six months of visits, split by outcome -----------------------------------
    six_months_ago = _month_start(today)
    for _ in range(5):
        six_months_ago = _prev_month_start(six_months_ago)
    rows = (
        appts.filter(date__gte=six_months_ago, date__lte=today)
        .annotate(month=TruncMonth("date"))
        .values("month")
        .annotate(
            completed=Count("id", filter=Q(status=S.COMPLETED)),
            missed=Count("id", filter=Q(status__in=[S.CANCELLED, S.NO_SHOW])),
        )
    )
    by_month = {row["month"].strftime("%Y-%m"): row for row in rows}
    months, cursor = [], six_months_ago
    while cursor <= today:
        row = by_month.get(cursor.strftime("%Y-%m"), {})
        months.append({
            "month": cursor.strftime("%Y-%m"), "label": cursor.strftime("%b"),
            "completed": row.get("completed", 0), "missed": row.get("missed", 0),
        })
        cursor = (cursor + timedelta(days=32)).replace(day=1)

    # Visits per department in the last 30 days ---------------------------------
    by_department = list(
        visits.filter(date__gt=today - timedelta(days=30), date__lte=today)
        .values("doctor__department__name")
        .annotate(count=Count("id"))
        .order_by("-count")
    )
    departments = [{"name": r["doctor__department__name"] or "Unassigned", "count": r["count"]} for r in by_department]

    # Doctors working today --------------------------------------------------------
    todays_load = dict(
        appts.filter(date=today).exclude(status=S.CANCELLED).values_list("doctor").annotate(c=Count("id"))
    )
    on_duty = [
        d for d in Doctor.objects.filter(is_active=True).select_related("department")
        if not d.available_days or weekday in d.available_days
    ]
    on_duty.sort(key=lambda d: (-todays_load.get(d.pk, 0), d.first_name))

    return {
        "today": today.isoformat(),
        "total_patients": patients.count(),
        # Datetime bounds rather than created_at__date, which needs MySQL time zone tables outside UTC.
        "new_patients_this_month": month_range(patients, "created_at", start_of(this_month)).count(),
        "new_patients_prev_period": month_range(patients, "created_at", start_of(last_month), start_of(prev_period_end)).count(),
        "total_doctors": Doctor.objects.filter(is_active=True).count(),
        "doctors_on_duty": len(on_duty),
        "total_departments": Department.objects.filter(is_active=True).count(),
        "appointments_today": today_counts,
        "appointments_this_month": month_range(visits, "date", this_month, today + timedelta(days=1)).count(),
        "appointments_prev_period": month_range(visits, "date", last_month, prev_period_end).count(),
        "revenue_this_month": money(month_range(revenue, "date", this_month)),
        "revenue_prev_period": money(month_range(revenue, "date", last_month, prev_period_end)),
        "visits_by_month": months,
        "visits_by_department": departments,
        "today_appointments": AppointmentSerializer(
            appts.filter(date=today).select_related("patient", "doctor", "doctor__department").order_by("time")[:8],
            many=True, context={"request": request},
        ).data,
        "doctors_today": [
            {
                "id": d.pk, "full_name": d.full_name, "gender": d.gender, "specialization": d.specialization,
                "department_name": d.department.name if d.department else "",
                "shift_start": d.shift_start.strftime("%H:%M") if d.shift_start else None,
                "shift_end": d.shift_end.strftime("%H:%M") if d.shift_end else None,
                "appointments_today": todays_load.get(d.pk, 0),
            }
            for d in on_duty[:6]
        ],
        "recent_patients": [
            {"id": p.pk, "mrn": p.mrn, "full_name": p.full_name, "gender": p.gender, "age": p.age,
             "blood_group": p.blood_group, "city": p.city, "created_at": p.created_at.isoformat()}
            for p in patients.order_by("-created_at")[:5]
        ],
    }
