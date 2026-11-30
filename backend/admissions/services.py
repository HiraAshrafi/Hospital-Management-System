"""
Admit, transfer, discharge and cancel. Every change locks the beds involved and runs in one transaction;
the database constraints (one open stay per bed, one active admission per patient) are the final guard.
"""
from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from notifications.models import Notification
from notifications.services import notify, notify_permission

from .models import ICU_WARD_TYPES, Admission, Bed, BedAssignment

OPEN_BED_STATUSES = (Bed.Status.AVAILABLE, Bed.Status.RESERVED)


def _lock_bed(bed_id) -> Bed:
    bed = Bed.objects.select_for_update().select_related("ward").filter(pk=bed_id).first()
    if bed is None:
        raise ValidationError({"bed": "Bed not found."})
    return bed


def _check_bed(bed: Bed, patient):
    if not bed.is_active or not bed.ward.is_active:
        raise ValidationError({"bed": f"{bed} is not in service."})
    if bed.status not in OPEN_BED_STATUSES:
        raise ValidationError({"bed": f"{bed} is {bed.get_status_display().lower()}. Choose an available bed."})
    if bed.ward.gender in ("male", "female") and patient.gender and patient.gender != bed.ward.gender:
        raise ValidationError({"bed": f"{bed.ward.name} is for {bed.ward.get_gender_display().lower()} patients."})


def _occupy(bed: Bed):
    bed.status = Bed.Status.OCCUPIED
    bed.save(update_fields=["status", "updated_at"])


def _free(bed: Bed, status=Bed.Status.CLEANING):
    bed.status = status
    bed.save(update_fields=["status", "updated_at"])


def _notify_admission(admission, title, level=Notification.Level.INFO):
    def send():
        doctor = admission.doctor
        body = f"{admission.patient.full_name} ({admission.patient.mrn}) · {admission.current_bed or 'no bed'}"
        if doctor.user_id:
            notify([doctor.user], title, body=body, link=f"/admissions/{admission.pk}",
                   category=Notification.Category.ADMISSION, level=level)
        if admission.current_bed and admission.current_bed.ward.ward_type in ICU_WARD_TYPES:
            notify_permission("admissions.manage", f"ICU: {title}", body=body, link=f"/admissions/{admission.pk}",
                              category=Notification.Category.ADMISSION, level=Notification.Level.WARNING)

    transaction.on_commit(send)


@transaction.atomic
def admit(*, patient, doctor, bed_id, user, **fields) -> Admission:
    if patient.deleted_at:
        raise ValidationError({"patient": "This patient record is archived."})
    if Admission.objects.select_for_update().filter(patient=patient, status=Admission.Status.ADMITTED).exists():
        raise ValidationError({"patient": f"{patient.full_name} is already admitted."})
    bed = _lock_bed(bed_id)
    _check_bed(bed, patient)
    try:
        with transaction.atomic():
            admission = Admission.objects.create(
                patient=patient, doctor=doctor, department=fields.pop("department", None) or doctor.department,
                current_bed=bed, created_by=user, **fields,
            )
            BedAssignment.objects.create(admission=admission, bed=bed, started_at=admission.admitted_at,
                                         daily_rate=bed.rate, reason=BedAssignment.Reason.ADMISSION, moved_by=user)
    except IntegrityError:
        raise ValidationError({"bed": "That bed or patient was just taken by another admission. Refresh and try again."})
    _occupy(bed)
    level = Notification.Level.DANGER if admission.admission_type == Admission.Type.EMERGENCY else Notification.Level.INFO
    _notify_admission(admission, f"{admission.get_admission_type_display()} admission: {patient.full_name}", level)
    return admission


@transaction.atomic
def transfer(admission: Admission, *, bed_id, user, notes="", when=None) -> Admission:
    admission = Admission.objects.select_for_update().get(pk=admission.pk)
    if admission.status != Admission.Status.ADMITTED:
        raise ValidationError({"detail": "Only admitted patients can be transferred."})
    if admission.current_bed_id == bed_id:
        raise ValidationError({"bed": "The patient is already in this bed."})
    when = when or timezone.now()
    new_bed = _lock_bed(bed_id)
    _check_bed(new_bed, admission.patient)
    current = BedAssignment.objects.select_for_update().filter(admission=admission, ended_at__isnull=True).first()
    old_bed = _lock_bed(current.bed_id) if current else None
    reason = BedAssignment.Reason.TRANSFER
    if old_bed and new_bed.ward.is_icu and not old_bed.ward.is_icu:
        reason = BedAssignment.Reason.ICU_STEP_UP
    elif old_bed and old_bed.ward.is_icu and not new_bed.ward.is_icu:
        reason = BedAssignment.Reason.ICU_STEP_DOWN
    try:
        with transaction.atomic():
            if current:
                current.ended_at = when
                current.save(update_fields=["ended_at"])
            BedAssignment.objects.create(admission=admission, bed=new_bed, started_at=when, daily_rate=new_bed.rate,
                                         reason=reason, notes=notes, moved_by=user)
    except IntegrityError:
        raise ValidationError({"bed": "That bed was just taken. Choose another."})
    if old_bed:
        _free(old_bed)
    _occupy(new_bed)
    admission.current_bed = new_bed
    admission.save(update_fields=["current_bed", "updated_at"])
    _notify_admission(admission, f"Patient moved: {admission.patient.full_name} → {new_bed}", Notification.Level.WARNING)
    return admission


@transaction.atomic
def discharge(admission: Admission, *, user, discharge_type, when=None, **fields) -> Admission:
    admission = Admission.objects.select_for_update().get(pk=admission.pk)
    if admission.status != Admission.Status.ADMITTED:
        raise ValidationError({"detail": "This admission is not active."})
    when = when or timezone.now()
    if when < admission.admitted_at:
        raise ValidationError({"discharged_at": "Discharge can't be before admission."})
    current = BedAssignment.objects.select_for_update().filter(admission=admission, ended_at__isnull=True).first()
    if current and when < current.started_at:
        raise ValidationError({"discharged_at": "Discharge can't be before the patient moved to their current bed."})
    if current:
        current.ended_at = when
        current.save(update_fields=["ended_at"])
        _free(_lock_bed(current.bed_id))
    admission.status = Admission.Status.DECEASED if discharge_type == Admission.DischargeType.DECEASED else Admission.Status.DISCHARGED
    admission.discharge_type = discharge_type
    admission.discharged_at = when
    admission.discharged_by = user
    for key, value in fields.items():
        setattr(admission, key, value)
    admission.save()
    _notify_admission(admission, f"Discharged: {admission.patient.full_name}", Notification.Level.SUCCESS)
    return admission


@transaction.atomic
def cancel(admission: Admission, *, user, reason="") -> Admission:
    """Undo an admission made by mistake (no charges). Only within 24 hours."""
    admission = Admission.objects.select_for_update().get(pk=admission.pk)
    if admission.status != Admission.Status.ADMITTED:
        raise ValidationError({"detail": "Only active admissions can be cancelled."})
    if timezone.now() - admission.admitted_at > timedelta(hours=24):
        raise ValidationError({"detail": "Admissions older than 24 hours can't be cancelled. Discharge the patient instead."})
    current = BedAssignment.objects.select_for_update().filter(admission=admission, ended_at__isnull=True).first()
    if current:
        current.ended_at = timezone.now()
        current.save(update_fields=["ended_at"])
        _free(_lock_bed(current.bed_id), Bed.Status.AVAILABLE)
    admission.status = Admission.Status.CANCELLED
    admission.notes = (admission.notes + f"\nCancelled: {reason}").strip() if reason else admission.notes
    admission.discharged_at = timezone.now()
    admission.discharged_by = user
    admission.save()
    return admission


def bed_charges(admission: Admission) -> dict:
    """Bed charge lines (per night; a move-day is billed once, to the new bed; minimum one day per admission)."""
    if admission.status == Admission.Status.CANCELLED:
        return {"lines": [], "total": Decimal("0"), "days": 0}
    stays = list(admission.bed_assignments.select_related("bed", "bed__ward"))
    lines = [{"bed": str(s.bed), "ward": s.bed.ward.name, "started_at": s.started_at, "ended_at": s.ended_at,
              "nights": s.nights, "daily_rate": s.daily_rate} for s in stays]
    if lines and sum(line["nights"] for line in lines) == 0:
        lines[-1]["nights"] = 1  # same-day discharge: one day in the last bed
    for line in lines:
        line["amount"] = line["daily_rate"] * line["nights"]
    return {"lines": lines, "total": sum((line["amount"] for line in lines), Decimal("0")),
            "days": sum(line["nights"] for line in lines)}
