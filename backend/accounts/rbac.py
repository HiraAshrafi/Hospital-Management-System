"""
Permission catalog and default roles.

Permissions are defined here in code and synced into the database after every `migrate` (see accounts.signals).
When a permission is new, it is granted to the system roles whose defaults include it. Existing roles that an
admin has customised are otherwise left alone.
"""

# (code, module, label)
PERMISSIONS = [
    ("dashboard.view", "Dashboard", "View dashboard and analytics"),

    ("patients.view", "Patients", "View patient list and basic profile"),
    ("patients.view_medical", "Patients", "View medical history, conditions, allergies and documents"),
    ("patients.create", "Patients", "Register patients"),
    ("patients.update", "Patients", "Edit patients and their medical records"),
    ("patients.delete", "Patients", "Archive patients"),

    ("doctors.view", "Doctors", "View doctors, schedules and performance"),
    ("doctors.manage", "Doctors", "Add and edit doctors, schedules and leave"),
    ("doctors.delete", "Doctors", "Archive doctors"),

    ("appointments.view", "Appointments", "View appointments and calendar"),
    ("appointments.create", "Appointments", "Book appointments"),
    ("appointments.update", "Appointments", "Reschedule and change appointment status"),
    ("appointments.cancel", "Appointments", "Cancel appointments"),
    ("appointments.delete", "Appointments", "Delete appointments"),

    ("departments.view", "Departments", "View departments and analytics"),
    ("departments.manage", "Departments", "Create, edit, deactivate departments and assign heads"),

    ("admissions.view", "Admissions & beds", "View admissions, wards and bed availability"),
    ("admissions.manage", "Admissions & beds", "Admit, transfer and discharge patients"),
    ("wards.manage", "Admissions & beds", "Set up wards and beds"),

    ("pharmacy.view", "Pharmacy", "View medicines, stock and expiry"),
    ("pharmacy.manage", "Pharmacy", "Manage medicines, categories and suppliers"),
    ("pharmacy.purchase", "Pharmacy", "Record purchases and receive stock"),
    ("pharmacy.sell", "Pharmacy", "Sell and dispense medicines"),

    ("lab.view", "Laboratory", "View lab requests and their status"),
    ("lab.manage", "Laboratory", "Manage test categories and tests"),
    ("lab.request", "Laboratory", "Order lab tests"),
    ("lab.process", "Laboratory", "Collect samples, enter results and upload reports"),
    ("lab.review", "Laboratory", "Review and verify lab results"),
    ("lab.view_results", "Laboratory", "Open lab results and reports"),

    ("prescriptions.view", "Prescriptions", "View prescriptions"),
    ("prescriptions.manage", "Prescriptions", "Write and edit prescriptions"),

    ("billing.view", "Billing", "View invoices and payments"),
    ("billing.manage", "Billing", "Create and edit invoices"),
    ("billing.collect", "Billing", "Record payments"),
    ("billing.discount", "Billing", "Give discounts"),
    ("billing.refund", "Billing", "Issue refunds"),

    ("expenses.view", "Expenses", "View expenses"),
    ("expenses.manage", "Expenses", "Record and edit expenses"),

    ("reports.view", "Reports", "View reports"),
    ("reports.export", "Reports", "Export reports to PDF and Excel"),

    ("staff.view", "Staff & users", "View staff and app users"),
    ("staff.manage", "Staff & users", "Add, edit, activate and deactivate staff and users"),
    ("roles.manage", "Staff & users", "Edit roles and their permissions"),
    ("audit.view", "Staff & users", "View activity logs and login history"),

    ("hospitals.view", "Hospital network", "View hospital directory and requests"),
    ("hospitals.manage", "Hospital network", "Manage hospital directory and review requests"),

    ("ambulances.view", "Ambulances", "View fleet, live map and trips"),
    ("ambulances.manage", "Ambulances", "Add and edit ambulances and rates"),
    ("ambulances.dispatch", "Ambulances", "Dispatch ambulances and update trips"),
    ("ambulances.drive", "Ambulances", "Drive: see own trips and update their progress"),

    ("branches.view", "Hospital", "View branches"),
    ("branches.manage", "Hospital", "Add, edit and close branches"),
    ("hospital.settings", "Hospital", "Edit the hospital profile and settings"),
    ("subscription.view", "Hospital", "View the subscription, modules and subscription invoices"),
]

ALL = [code for code, _, _ in PERMISSIONS]


def _module(*prefixes):
    return [code for code in ALL if code.split(".")[0] in prefixes]


# code: (name, description, permission codes)
DEFAULT_ROLES = {
    "super_admin": ("Super Admin", "Full access, including roles and permissions.", ALL),
    "hospital_admin": (
        "Hospital Admin", "Runs one hospital: every module, staff, custom roles, branches and settings.",
        ALL,
    ),
    "branch_manager": (
        "Branch Manager", "Runs the branches they are assigned to.",
        [c for c in ALL if c not in ("roles.manage", "branches.manage", "hospital.settings", "audit.view", "subscription.view")],
    ),
    "doctor": (
        "Doctor", "Sees their patients, writes prescriptions, orders and reviews lab tests.",
        ["dashboard.view", "patients.view", "patients.view_medical", "patients.update",
         "doctors.view", "departments.view",
         "appointments.view", "appointments.update",
         "admissions.view", "pharmacy.view",
         "lab.view", "lab.request", "lab.review", "lab.view_results",
         "prescriptions.view", "prescriptions.manage"],
    ),
    "receptionist": (
        "Receptionist", "Registers patients, books appointments, admits patients and takes payments.",
        ["dashboard.view", "patients.view", "patients.create", "patients.update",
         "doctors.view", "departments.view",
         "appointments.view", "appointments.create", "appointments.update", "appointments.cancel",
         "admissions.view", "admissions.manage",
         "billing.view", "billing.manage", "billing.collect",
         "hospitals.view", "ambulances.view", "ambulances.dispatch", "lab.view"],
    ),
    "nurse": (
        "Nurse", "Cares for admitted patients: wards, beds, transfers and medical records.",
        ["dashboard.view", "patients.view", "patients.view_medical", "patients.update",
         "doctors.view", "departments.view", "appointments.view",
         "admissions.view", "admissions.manage",
         "lab.view", "lab.view_results", "prescriptions.view", "pharmacy.view"],
    ),
    "pharmacist": (
        "Pharmacist", "Runs the pharmacy: stock, purchases, sales and expiry.",
        ["dashboard.view", "patients.view", "prescriptions.view",
         "pharmacy.view", "pharmacy.manage", "pharmacy.purchase", "pharmacy.sell",
         "billing.view", "reports.view"],
    ),
    "lab_technician": (
        "Laboratory Technician", "Collects samples, enters results and uploads reports.",
        ["dashboard.view", "patients.view", "lab.view", "lab.manage", "lab.process", "lab.view_results"],
    ),
    "accountant": (
        "Accountant", "Billing, payments, refunds, expenses and financial reports.",
        ["dashboard.view", "patients.view",
         "billing.view", "billing.manage", "billing.collect", "billing.discount", "billing.refund",
         "expenses.view", "expenses.manage", "reports.view", "reports.export", "pharmacy.view"],
    ),
    "ambulance_driver": (
        "Ambulance Driver", "Sees their own trips and updates pickup and drop-off.",
        ["ambulances.view", "ambulances.drive"],
    ),
    "hr_manager": (
        "HR Manager", "Staff accounts, doctors and departments.",
        ["dashboard.view", "staff.view", "staff.manage", "doctors.view", "doctors.manage",
         "departments.view", "departments.manage", "reports.view", "audit.view"],
    ),
}
