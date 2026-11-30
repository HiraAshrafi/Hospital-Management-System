"""
Django settings for the Hospital Management System admin panel API.

All environment-specific values are read from backend/.env (see .env.example).
"""
import os
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env_list(name, default=""):
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "dev-only-insecure-key-change-me")
DEBUG = os.getenv("DJANGO_DEBUG", "True").lower() == "true"
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third party
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "corsheaders",
    "django_filters",
    "drf_spectacular",
    # Local
    "core",
    "tenancy",
    "audit",
    "notifications",
    "accounts",
    "dashboard",
    "hospitals.apps.HospitalsConfig",
    "hms",
    "ambulances",
    "admissions",
    "billing",
    "app_api",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.TenantDBContextMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# ---------------------------------------------------------------------------
# Database: MySQL or PostgreSQL.
#   DATABASE_URL=postgresql://user:pass@host:5432/dbname?sslmode=require   (hosted databases), or
#   DB_ENGINE=postgresql + POSTGRES_* values, or DB_ENGINE=mysql + MYSQL_* values (the default).
# ---------------------------------------------------------------------------
def _mysql(name, user, password, host, port, options=None):
    return {
        "ENGINE": "django.db.backends.mysql",
        "NAME": name,
        "USER": user,
        "PASSWORD": password,
        "HOST": host,
        "PORT": port,
        "OPTIONS": {"charset": "utf8mb4", "init_command": "SET sql_mode='STRICT_TRANS_TABLES'", **(options or {})},
    }


def _postgresql(name, user, password, host, port, options=None):
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": name,
        "USER": user,
        "PASSWORD": password,
        "HOST": host,
        "PORT": port,
        "OPTIONS": options or {},
        "CONN_MAX_AGE": int(os.getenv("DB_CONN_MAX_AGE", "60")),
        "CONN_HEALTH_CHECKS": True,
    }


def _database_from_url(url):
    """postgres://, postgresql:// or mysql:// URL -> Django DATABASES entry. Query values become OPTIONS."""
    parts = urlsplit(url)
    builders = {"postgres": _postgresql, "postgresql": _postgresql, "mysql": _mysql}
    builder = builders.get(parts.scheme.split("+")[0])
    if builder is None:
        raise ImproperlyConfigured(f"DATABASE_URL scheme '{parts.scheme}' is not supported; use postgresql:// or mysql://")
    return builder(
        unquote(parts.path.lstrip("/")),
        unquote(parts.username or ""),
        unquote(parts.password or ""),
        parts.hostname or "",
        str(parts.port or ""),
        {key: values[-1] for key, values in parse_qs(parts.query).items()},
    )


DB_ENGINE = os.getenv("DB_ENGINE", "mysql").strip().lower()

if os.getenv("DATABASE_URL", "").strip():
    _default_db = _database_from_url(os.environ["DATABASE_URL"].strip())
elif DB_ENGINE in ("postgresql", "postgres"):
    _default_db = _postgresql(
        os.getenv("POSTGRES_DB", "hospital_management_system"),
        os.getenv("POSTGRES_USER", "postgres"),
        os.getenv("POSTGRES_PASSWORD", ""),
        os.getenv("POSTGRES_HOST", "127.0.0.1"),
        os.getenv("POSTGRES_PORT", "5432"),
        {"sslmode": os.environ["POSTGRES_SSLMODE"]} if os.getenv("POSTGRES_SSLMODE") else None,
    )
elif DB_ENGINE == "mysql":
    _default_db = _mysql(
        os.getenv("MYSQL_DATABASE", "hospital_management_system"),
        os.getenv("MYSQL_USER", "root"),
        os.getenv("MYSQL_PASSWORD", ""),
        os.getenv("MYSQL_HOST", "127.0.0.1"),
        os.getenv("MYSQL_PORT", "3306"),
    )
else:
    raise ImproperlyConfigured(f"DB_ENGINE must be 'mysql' or 'postgresql', not '{DB_ENGINE}'")

DATABASES = {"default": _default_db}

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = os.getenv("DJANGO_TIME_ZONE", "UTC")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
# Sensitive uploads (patient documents, lab reports): no public URL, served only through permission-checked API views.
PRIVATE_MEDIA_ROOT = Path(os.getenv("PRIVATE_MEDIA_ROOT", BASE_DIR / "private_media"))

# Upload limits (per request). Individual file fields add their own size/type checks (core/files.py).
DATA_UPLOAD_MAX_MEMORY_SIZE = 12 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
FILE_UPLOAD_PERMISSIONS = 0o640

# Security headers. HTTPS-only settings switch on automatically when DEBUG is off.
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = "same-origin"
if not DEBUG:
    SECURE_SSL_REDIRECT = os.getenv("SECURE_SSL_REDIRECT", "True").lower() == "true"
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = int(os.getenv("SECURE_HSTS_SECONDS", "31536000"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    if SECRET_KEY.startswith("dev-only") or SECRET_KEY == "change-me":
        raise ImproperlyConfigured("Set a real DJANGO_SECRET_KEY in .env before running with DEBUG=False.")

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# REST framework / JWT
# ---------------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    # Staff API: active staff + the role permission each view declares in `rbac_perms` (see core/permissions.py).
    # Mobile-app views set their own permission_classes.
    "DEFAULT_PERMISSION_CLASSES": (
        "core.permissions.RolePermission",
    ),
    "DEFAULT_PAGINATION_CLASS": "config.pagination.StandardPagination",
    "DEFAULT_FILTER_BACKENDS": (
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ),
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    # Global per-user / per-IP limits, plus tighter scoped limits for login and password reset.
    "DEFAULT_THROTTLE_CLASSES": (
        "rest_framework.throttling.ScopedRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
        "rest_framework.throttling.AnonRateThrottle",
    ),
    "DEFAULT_THROTTLE_RATES": {
        "auth": os.getenv("THROTTLE_AUTH", "20/min"),
        "password_reset": os.getenv("THROTTLE_PASSWORD_RESET", "5/hour"),
        "user": os.getenv("THROTTLE_USER", "5000/hour"),
        "anon": os.getenv("THROTTLE_ANON", "2000/hour"),
        "tracking": os.getenv("THROTTLE_TRACKING", "600/min"),
    },
}

# ---------------------------------------------------------------------------
# API docs (drf-spectacular): /api/docs/ (all), /api/docs/mobile/ (app only), /api/redoc/
# ---------------------------------------------------------------------------
APP_NAME = "Hospital Management System"
SPECTACULAR_SETTINGS = {
    "TITLE": f"{APP_NAME} API",
    "DESCRIPTION": (
        "REST API for the hospital admin panel (`/api/...`, staff only) and the mobile app (`/api/app/...`).\n\n"
        "**Auth:** send `Authorization: Bearer <access token>` from login/register. Access tokens last 60 minutes; "
        "use the refresh token at `/api/app/auth/refresh/` to get a new pair.\n\n"
        "**Errors:** `{\"detail\": \"message\"}` or `{\"field\": [\"message\"]}` with a 4xx status.\n\n"
        "**Lists** are paginated: `{count, next, previous, results}`; use `?page=` and `?page_size=` (max 100)."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SERVE_PERMISSIONS": ["rest_framework.permissions.AllowAny"],
    "SERVE_AUTHENTICATION": [],
    "COMPONENT_SPLIT_REQUEST": True,
    "SCHEMA_PATH_PREFIX": r"/api",
    "POSTPROCESSING_HOOKS": [
        "drf_spectacular.hooks.postprocess_schema_enums",
        "app_api.schema.tag_admin_endpoints",
    ],
    "TAGS": [
        {"name": "App · Auth", "description": "Register, login, tokens, forgot/reset password."},
        {"name": "App · Profile", "description": "The signed-in user's account and medical profile."},
        {"name": "App · Doctors & hospitals", "description": "Public browsing: departments, doctors (with free slots), hospitals."},
        {"name": "App · Appointments", "description": "Book, list and cancel doctor appointments."},
        {"name": "App · Ambulance", "description": "Fare estimate, request an ambulance, live tracking, cancel."},
        {"name": "App · Hospital requests", "description": "Claim a hospital or add one that isn't listed."},
    ],
    "ENUM_NAME_OVERRIDES": {
        "AppointmentTypeEnum": "hms.models.Appointment.Type",
        "AppointmentStatusEnum": "hms.models.Appointment.Status",
        "AmbulanceTypeEnum": "ambulances.models.Ambulance.Type",
        "AmbulanceStatusEnum": "ambulances.models.Ambulance.Status",
        "TripStatusEnum": "ambulances.models.AmbulanceTrip.Status",
        "HospitalTypeEnum": "hospitals.models.Hospital.Type",
        "HospitalRequestTypeEnum": "hospitals.models.HospitalRequest.Type",
        "HospitalRequestStatusEnum": "hospitals.models.HospitalRequest.Status",
        "GenderEnum": "accounts.models.User.Gender",
        "AdmissionStatusEnum": "admissions.models.Admission.Status",
        "BedStatusEnum": "admissions.models.Bed.Status",
        "InvoiceStatusEnum": "billing.models.Invoice.Status",
        "PaymentStatusEnum": "billing.models.Payment.Status",
        "ConditionStatusEnum": "hms.models.MedicalCondition.Status",
    },
    "SWAGGER_UI_SETTINGS": {"persistAuthorization": True, "filter": True, "tryItOutEnabled": True},
}

# ---------------------------------------------------------------------------
# Email (password reset codes). Prints to the console unless SMTP is configured in .env.
# ---------------------------------------------------------------------------
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = os.getenv("EMAIL_HOST", "")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "True").lower() == "true"
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", f"{APP_NAME} <no-reply@localhost>")

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=int(os.getenv("JWT_ACCESS_MINUTES", "60"))),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=int(os.getenv("JWT_REFRESH_DAYS", "7"))),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
}

# ---------------------------------------------------------------------------
# CORS (Next.js frontend)
# ---------------------------------------------------------------------------
CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS", "http://localhost:3000")

# ---------------------------------------------------------------------------
# Online payments (SSLCommerz). Credentials stay on the server; leave empty to turn online payment off.
# ---------------------------------------------------------------------------
SSLCOMMERZ_STORE_ID = os.getenv("SSLCOMMERZ_STORE_ID", "")
SSLCOMMERZ_STORE_PASSWORD = os.getenv("SSLCOMMERZ_STORE_PASSWORD", "")
SSLCOMMERZ_SANDBOX = os.getenv("SSLCOMMERZ_SANDBOX", "True").lower() == "true"
PUBLIC_API_URL = os.getenv("PUBLIC_API_URL", "http://localhost:8000/api")  # how the gateway reaches this backend
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:3000")

# Number of reverse proxies we run in front of Django (e.g. 1 for nginx). 0 = trust only the direct connection,
# so a client can't fake its IP in audit logs and login history with an X-Forwarded-For header.
TRUSTED_PROXY_COUNT = int(os.getenv("TRUSTED_PROXY_COUNT", "0"))
