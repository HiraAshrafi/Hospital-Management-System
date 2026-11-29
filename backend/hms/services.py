"""Side effects of appointment changes: in-app notifications for the doctor and an email to the patient."""
import logging

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction

from notifications.models import Notification
from notifications.services import notify

logger = logging.getLogger(__name__)

EVENTS = {
    "booked": ("New appointment", "booked", Notification.Level.INFO),
    "rescheduled": ("Appointment rescheduled", "moved to", Notification.Level.WARNING),
    "cancelled": ("Appointment cancelled", "cancelled", Notification.Level.DANGER),
    "reminder": ("Appointment tomorrow", "is tomorrow", Notification.Level.INFO),
}


def _when(appointment):
    return f"{appointment.date:%a %d %b} at {appointment.time:%H:%M}"


def notify_appointment(appointment, event, *, actor=None, note=""):
    title, verb, level = EVENTS[event]
    patient, doctor = appointment.patient, appointment.doctor

    def send():
        # Doctor (if they have a login), unless they made the change themselves.
        if doctor.user_id and doctor.user_id != getattr(actor, "pk", None):
            notify([doctor.user], f"{title}: {patient.full_name}",
                   body=f"{patient.full_name} ({patient.mrn}) {verb} {_when(appointment)}." + (f" {note}" if note else ""),
                   link="/appointments", category=Notification.Category.APPOINTMENT, level=level)
        # Patient email.
        if patient.email:
            lines = {
                "booked": f"Your appointment with Dr. {doctor.full_name} is booked for {_when(appointment)}.",
                "rescheduled": f"Your appointment with Dr. {doctor.full_name} has moved to {_when(appointment)}.",
                "cancelled": f"Your appointment with Dr. {doctor.full_name} on {_when(appointment)} has been cancelled."
                             + (f" Reason: {note}" if note else ""),
                "reminder": f"Reminder: you have an appointment with Dr. {doctor.full_name} {_when(appointment)}.",
            }
            try:
                send_mail(f"{settings.APP_NAME}: {title}",
                          f"Dear {patient.full_name},\n\n{lines[event]}\n\nPatient ID: {patient.mrn}\n",
                          None, [patient.email], fail_silently=False)
            except Exception:
                logger.exception("Could not email patient %s", patient.pk)

    transaction.on_commit(send)
