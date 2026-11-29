"""
Forgot-password flow for the mobile app (three screens):

1. POST auth/forgot-password/     {email}            → a 6-digit code is emailed (valid 15 min)
2. POST auth/verify-reset-code/   {email, code}      → returns a short-lived reset_token
3. POST auth/reset-password/      {reset_token, new_password}

Responses never reveal whether an email is registered. A code allows 5 wrong tries.
A successful reset signs the user out on every other device.
"""
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core import signing
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from accounts.models import User

from .models import PasswordResetCode

CODE_TTL = timedelta(minutes=15)
MAX_ATTEMPTS = 5
RESET_TOKEN_MAX_AGE = 10 * 60  # seconds the app has to submit the new password after verifying
_SALT = "app_api.password-reset"


class ResetError(Exception):
    pass


def _active_user(email):
    return User.objects.filter(email__iexact=email.strip(), is_active=True).first()


def send_reset_code(email):
    """Email a new code if the account exists. Silent otherwise (no account enumeration)."""
    user = _active_user(email)
    if user is None:
        return
    code = f"{secrets.randbelow(1_000_000):06d}"
    with transaction.atomic():
        # Only the newest code works.
        PasswordResetCode.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())
        PasswordResetCode.objects.create(user=user, code_hash=make_password(code), expires_at=timezone.now() + CODE_TTL)
    minutes = int(CODE_TTL.total_seconds() // 60)
    send_mail(
        subject=f"{settings.APP_NAME}: your password reset code",
        message=(
            f"Hello {user.full_name or ''},\n\n"
            f"Your password reset code is {code}. It expires in {minutes} minutes.\n\n"
            "If you didn't ask to reset your password, you can ignore this email."
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
    )


def verify_code(email, code):
    """Check the code and return a signed reset token for the final step."""
    user = _active_user(email)
    invalid = ResetError("The code is wrong or has expired. Request a new one.")
    if user is None:
        raise invalid
    wrong = None
    with transaction.atomic():
        record = (PasswordResetCode.objects.select_for_update()
                  .filter(user=user, used_at__isnull=True).order_by("-created_at").first())
        if record is None or record.expires_at < timezone.now() or record.attempts >= MAX_ATTEMPTS:
            raise invalid
        if not check_password(code.strip(), record.code_hash):
            record.attempts += 1
            record.save(update_fields=["attempts"])
            left = MAX_ATTEMPTS - record.attempts
            wrong = ResetError(f"The code is wrong. {left} tr{'y' if left == 1 else 'ies'} left." if left else invalid.args[0])
    # Raised after the transaction so the failed attempt is counted (an exception inside would roll it back).
    if wrong:
        raise wrong
    return signing.dumps({"u": user.pk, "c": record.pk}, salt=_SALT)


@transaction.atomic
def reset_password(reset_token, new_password):
    try:
        data = signing.loads(reset_token, salt=_SALT, max_age=RESET_TOKEN_MAX_AGE)
    except signing.BadSignature:
        raise ResetError("This reset link has expired. Start again from \"Forgot password\".")
    record = (PasswordResetCode.objects.select_for_update().select_related("user")
              .filter(pk=data.get("c"), user_id=data.get("u"), used_at__isnull=True).first())
    if record is None or not record.user.is_active:
        raise ResetError("This reset link has already been used. Start again from \"Forgot password\".")
    user = record.user
    user.set_password(new_password)
    user.save(update_fields=["password"])
    record.used_at = timezone.now()
    record.save(update_fields=["used_at"])
    logout_everywhere(user)
    return user


def logout_everywhere(user):
    """Blacklist every refresh token issued to the user (their other devices must log in again)."""
    for token in OutstandingToken.objects.filter(user=user).exclude(blacklistedtoken__isnull=False):
        BlacklistedToken.objects.get_or_create(token=token)
