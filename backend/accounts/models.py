from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models
from django.utils import timezone


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("Email is required")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        if not extra_fields["is_staff"] or not extra_fields["is_superuser"]:
            raise ValueError("Superuser must have is_staff=True and is_superuser=True")
        return self._create_user(email, password, **extra_fields)


class Permission(models.Model):
    """One thing a role can be allowed to do, e.g. "patients.view". Synced from accounts.rbac.PERMISSIONS."""

    code = models.CharField(max_length=60, unique=True)
    module = models.CharField(max_length=40)
    label = models.CharField(max_length=150)

    class Meta:
        ordering = ["module", "code"]
        db_table = "accounts_rbac_permission"

    def __str__(self):
        return self.code


class Role(models.Model):
    """A job role (Doctor, Nurse, Accountant…) with the permissions it grants."""

    # Empty = a built-in role shared by every hospital (changed only by the platform).
    tenant = models.ForeignKey("tenancy.Tenant", null=True, blank=True, on_delete=models.CASCADE, related_name="roles")
    code = models.SlugField(max_length=40)
    name = models.CharField(max_length=80)
    description = models.CharField(max_length=255, blank=True)
    is_system = models.BooleanField(default=False, help_text="Built-in roles can be edited but not deleted")
    is_active = models.BooleanField(default=True)
    permissions = models.ManyToManyField(Permission, blank=True, related_name="roles")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["code"], condition=models.Q(tenant__isnull=True), name="unique_system_role_code"),
            models.UniqueConstraint(fields=["name"], condition=models.Q(tenant__isnull=True), name="unique_system_role_name"),
            models.UniqueConstraint(fields=["tenant", "code"], name="unique_role_code_per_tenant"),
            models.UniqueConstraint(fields=["tenant", "name"], name="unique_role_name_per_tenant"),
        ]

    def __str__(self):
        return self.name


class User(AbstractBaseUser, PermissionsMixin):
    """App user. Admin-panel users are the ones with is_staff=True; what they may do comes from `role`."""

    class Gender(models.TextChoices):
        MALE = "male", "Male"
        FEMALE = "female", "Female"
        OTHER = "other", "Other"

    email = models.EmailField(unique=True)
    full_name = models.CharField(max_length=150, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    gender = models.CharField(max_length=10, choices=Gender.choices, blank=True)
    country = models.CharField(max_length=100, blank=True)
    avatar = models.ImageField(upload_to="avatars/", blank=True, null=True)

    role = models.ForeignKey(Role, null=True, blank=True, on_delete=models.PROTECT, related_name="users")
    # Hospital this staff member works for. Empty for platform staff and for mobile-app patients.
    tenant = models.ForeignKey("tenancy.Tenant", null=True, blank=True, on_delete=models.PROTECT, related_name="users")
    # Branches the user may work in. Empty = every branch of their hospital.
    branches = models.ManyToManyField("tenancy.Branch", blank=True, related_name="users")

    # Personal health profile kept by the mobile-app user; copied into each hospital's patient record.
    date_of_birth = models.DateField(null=True, blank=True)
    blood_group = models.CharField(max_length=3, blank=True)
    address = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    emergency_contact_name = models.CharField(max_length=150, blank=True)
    emergency_contact_phone = models.CharField(max_length=30, blank=True)
    allergies = models.TextField(blank=True)
    medical_notes = models.TextField(blank=True)

    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]

    class Meta:
        ordering = ["-date_joined"]

    def __str__(self):
        return self.email

    def has_code(self, code: str) -> bool:
        from core.permissions import has_perm_code

        return has_perm_code(self, code)


class StaffProfile(models.Model):
    """HR record for a staff member (doctors also have a hms.Doctor profile linked to the same user)."""

    class EmploymentType(models.TextChoices):
        FULL_TIME = "full_time", "Full-time"
        PART_TIME = "part_time", "Part-time"
        CONTRACT = "contract", "Contract"
        INTERN = "intern", "Intern"

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="staff_profile")
    employee_id = models.CharField(max_length=20, unique=True, null=True, blank=True, editable=False)
    designation = models.CharField(max_length=100, blank=True)
    department = models.ForeignKey(
        "hms.Department", null=True, blank=True, on_delete=models.SET_NULL, related_name="staff",
    )
    branch = models.ForeignKey("tenancy.Branch", null=True, blank=True, on_delete=models.SET_NULL, related_name="staff_profiles")
    employment_type = models.CharField(max_length=20, choices=EmploymentType.choices, default=EmploymentType.FULL_TIME)
    joining_date = models.DateField(null=True, blank=True)
    national_id = models.CharField("national ID", max_length=30, blank=True)
    address = models.CharField(max_length=255, blank=True)
    emergency_contact_name = models.CharField(max_length=150, blank=True)
    emergency_contact_phone = models.CharField(max_length=30, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["employee_id"]

    def __str__(self):
        return f"{self.employee_id or 'staff'} – {self.user}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.employee_id:
            self.employee_id = f"EMP{self.pk:05d}"
            super().save(update_fields=["employee_id"])
