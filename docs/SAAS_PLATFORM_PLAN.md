# AshrafiTech HMS: SaaS Platform Plan

Living plan for turning the existing single-hospital admin into a multi-hospital, subscription-based SaaS platform.
Each stage lists what "done" means, so status stays honest. Last updated: 2026-11-29.

## 1. Audit of the current system

**Stack.** Next.js 16 (App Router, React 19, TypeScript, Tailwind 4) + Django 6 / DRF 3.18 + SimpleJWT, PostgreSQL 18.
One repository: `backend/`, `frontend/`, `docs/`. 57 backend tests, 151 API routes (27 for the mobile app), 27 admin pages.

| Area | Status today | Where |
|---|---|---|
| Auth: JWT access/refresh, rotation, blacklist, login history, throttling | Done | `accounts`, `audit` |
| RBAC: 49 permissions, 9 roles, enforced per API view (`rbac_perms`) and in the sidebar | Done (single hospital) | `accounts/rbac.py`, `core/permissions.py` |
| Audit log (field-level diffs, sensitive views/downloads) | Done | `audit` |
| Patients / EHR: MRN, allergies, conditions, history, private documents, archive | Done | `hms` |
| Doctors: weekly schedules, leave, performance | Done (single chamber) | `hms` |
| Appointments: DB-enforced no double booking, reschedule, cancel, calendar, notifications | Done | `hms` |
| Departments + analytics | Done | `hms` |
| IPD: wards, beds, ICU, admit/transfer/discharge, bed board, per-night charges | Done | `admissions` |
| Billing: invoices, VAT, discounts, payments, refunds, SSLCommerz (server-side) | Done | `billing` |
| Ambulances: fleet, live GPS, dispatch, fares, driver devices | Done | `ambulances` |
| Hospital directory + claim requests (mobile marketplace) | Done | `hospitals` (app label `masjids`) |
| Mobile patient API | Done | `app_api` |
| **Multi-tenancy, branches** | Missing | All data belongs to one implicit hospital |
| **Subscriptions / module licensing** | Missing | |
| Prescriptions, pharmacy, laboratory, radiology | Missing | |
| Accounting ERP, HR, payroll, attendance, inventory, assets | Missing | Patient billing exists |
| Operation theater, blood bank | Missing | |
| AI Intelligence Center | Missing | |
| Dark mode, design-system pages for new modules | Partial | Light theme tokens in `globals.css` |
| Docker, CI/CD, staging/prod config, object storage, monitoring | Missing | Local dev only |

**Known architectural debt to fix while upgrading**
- Every table is implicitly single-tenant; IDs from one hospital are valid input anywhere.
- `Patient.user` is one-to-one, so a mobile user can belong to only one hospital.
- The global hospital directory (`hospitals.Hospital`) is a listing for the app, not a customer. It stays a platform feature
  and is renamed in the UI to "Hospital Directory" so it is not confused with tenant hospitals.

## 2. Target architecture: modular monolith

One Django project, one database, apps grouped by bounded context. Apps talk through `services.py` functions, not each
other's views, so any app can later move to its own service.

```
platform:  tenancy (tenants, branches, modules, plans, subscriptions)  accounts  audit  notifications  core
clinical:  hms (patients/EHR, doctors, departments, OPD)  admissions (IPD)  prescriptions  pharmacy  laboratory  ot_bloodbank
operations: ambulances  billing  finance (ledger, expenses)  hr (employees, payroll, attendance)  inventory
intelligence: ai (providers, usage, features)   reporting
public:    app_api (mobile marketplace)  hospitals (directory)
```

Request pipeline for every staff API call:
1. JWT authentication.
2. `core.permissions.RolePermission`: active staff; resolves `request.tenant` and allowed branches; checks the module
   licence (`required_module`); checks the role permission (`rbac_perms`); sets the PostgreSQL tenant context.
3. Viewsets inherit `TenantViewSetMixin`: every queryset filtered by tenant (and branch where it applies); new rows get
   the tenant automatically.
4. Serializers inherit `TenantModelSerializer`: every related-object field only accepts objects of the same tenant.
5. PostgreSQL Row-Level Security on every tenant table: even a query that forgets its filter returns only the current
   tenant's rows.

## 3. Multi-tenancy design

- **Tenant** = a customer hospital (organisation): name, slug, contact, logo, timezone, currency, status
  (active / suspended). **Branch** belongs to one tenant; exactly one main branch per tenant.
- Every tenant-owned table has a non-null `tenant_id` (indexed); records also carry `branch_id` where location matters
  (appointments, doctor schedules/chambers, wards, admissions, invoices, payments, ambulances, staff).
- Child records copy the tenant of their parent automatically (an appointment takes its patient's tenant) and the
  model refuses to save if related records belong to different tenants.
- **Users.** `tenant = NULL` + Super Admin role = platform staff (see every hospital, switch into one with a header).
  Tenant users see only their hospital; users limited to some branches see only those branches.
  Mobile-app patients have no tenant; each hospital they visit gets its own patient record (`Patient` unique per
  tenant + user).
- **Row-Level Security**: policy `tenant_id = current_setting('app.tenant_id')` when a tenant context is set; system jobs,
  migrations and the public marketplace run without a context.
- **Existing data** is moved into a first tenant, "AshrafiTech Demo Hospital", with a "Main Branch", on an Enterprise
  subscription. No existing feature changes behaviour for its users.

## 4. Roles and permissions

- Permissions stay `module.action` (view / create / update / delete / special), checked by the backend on every view.
- System roles (no tenant) are shared templates and can only be changed by the platform. Hospitals create their own
  custom roles (tenant-scoped) and assign them. New system roles: **Branch Manager**, **Ambulance Driver**.
- Screen-level access = the permission on each sidebar item; action-level = the permission on each API action.
- Branch-specific access via the user's allowed branches.

## 5. Subscriptions and module licensing

- **Module** catalog: `opd`, `ipd`, `ehr`, `prescription`, `pharmacy`, `laboratory`, `ambulance`, `erp`, `ot_bloodbank`,
  `ai`. Core features (dashboard, patients, doctors, departments, billing, staff, roles, settings, audit) are always on.
- **Plans**: Starter, Professional, Enterprise, Custom; monthly/yearly price, included modules, user/branch/AI limits.
- **Subscription** per tenant: plan, cycle, period, status (trial / active / past due / expired / cancelled), auto-renew,
  the enabled module set (Super Admin can switch modules on/off), limit overrides.
- **Subscription invoices** and payment history for the platform's own revenue.
- Enforcement: views declare `required_module`; a disabled or expired module returns `403` from the API and disappears
  from the sidebar. User and branch limits are checked when creating users/branches.

## 6. Module roadmap

| # | Module | Builds on | Still to build |
|---|---|---|---|
| 01 | OPD & appointments | appointments, schedules, leave | branch chambers, digital queue (token numbers, display), SMS/WhatsApp reminders |
| 02 | IPD & beds | admissions | cabins (ward type exists), nursing station dashboard, daily treatment charts |
| 03 | EHR / EMR | patient records | UHID per tenant (MRN), lab/prescription history views once those modules exist |
| 04 | Doctors & smart prescription | doctors | prescriptions, templates, medicine database, interaction alerts, PDF, commission tracking |
| 05 | Pharmacy | — | POS with barcode/QR, batches, expiry, low stock, reorder suggestions, suppliers, purchases, sales, requisitions |
| 06 | Laboratory & radiology | billing source registry | catalog, orders, samples, results, verification, QR-verified reports, imaging viewer, machine integration hooks |
| 07 | Ambulance | ambulances | oxygen/ICU filters, driver role and own-trip access |
| 08 | Hospital ERP | billing | double-entry ledger, expenses, daily collection, HR, payroll, attendance, inventory, assets |
| 09 | OT & blood bank | — | OT scheduling, surgical teams, anaesthesia records, donors, blood bags, alerts, issues |
| AI | AI Intelligence Center | audit, billing, pharmacy data | provider config, usage/cost, six AI features (see §7) |

## 7. AI Intelligence Center

- **Providers** behind one interface (`ai/providers`): Anthropic Claude by default; others pluggable. Keys are stored
  encrypted on the server, never sent to the browser; only the last 4 characters are ever shown.
- **Privacy**: requests are de-identified before leaving the server (names, phone numbers, IDs, addresses replaced with
  placeholders). Sending identifiable data requires the hospital to enable it explicitly after confirming consent and
  a data-processing agreement.
- **Human in the loop**: AI produces drafts and flags only. Prescriptions need doctor approval; triage shows a "not a
  diagnosis" notice and emergency guidance; report summaries are labelled informational; fraud detection raises alerts
  with the supporting transactions and never accuses.
- **Usage**: every request logged (feature, tokens, cost, latency, user, tenant); monthly limits per subscription.
- Non-LLM features (pharmacy forecasting, billing anomaly rules, appointment trends) run on the hospital's own data with
  statistical methods, so they work without an external provider.

## 8. Security

Already in place: JWT with rotation and blacklist, per-view RBAC, throttling, private file storage with type checks,
audit logging, field-level hiding of medical data, security headers, HSTS/SSL when `DEBUG=False`, trusted-proxy IPs.
To add: tenant isolation (above), encryption of secrets at rest (AI keys, gateway credentials), per-tenant rate limits,
password policy and session list/revoke, backup encryption.

## 9. Cloud and delivery

- Docker images for backend and frontend; `docker-compose` for local; environment-based settings (dev/staging/prod).
- Managed PostgreSQL with automated backups and point-in-time recovery; object storage (S3-compatible) for documents.
- Health check endpoint, structured logging, error tracking (Sentry), uptime monitoring.
- GitHub Actions: lint, type-check, tests, build on every push; deploy staging from `dev`, production from `main`.

## 10. Stages

| Stage | Scope | Done when |
|---|---|---|
| S1 | Tenancy, branches, module licensing, plans, subscriptions, tenant-aware RBAC, RLS, data migration | Isolation tests pass (cross-tenant reads/writes refused at API and DB level); existing tests pass |
| S2 | Super Admin dashboard, hospital/branch/subscription screens, tenant switcher, module-aware sidebar, dark mode | Screens use live APIs; browser check clean |
| S3 | OPD: branch chambers, queue, reminders (SMS/WhatsApp providers) | Queue and reminder tests |
| S4 | Prescriptions + medicine database + interaction alerts + PDF | Prescription tests, PDF renders |
| S5 | Pharmacy | Stock/FEFO/expiry/POS tests |
| S6 | Laboratory & radiology | Order-to-verified-report tests |
| S7 | ERP: ledger, expenses, HR, payroll, attendance, inventory, assets | Ledger balances; payroll tests |
| S8 | OT & blood bank | Scheduling and blood stock tests |
| S9 | AI Center + six AI features | Provider mocked in tests; privacy filter tests |
| S10 | Reports & analytics with PDF/Excel export | Export tests |
| S11 | Docker, CI/CD, environments, backups, monitoring | Pipeline green; restore drill documented |

## 11. Decisions taken (change any of these and the plan adjusts)

1. A tenant is one customer hospital with branches (not a group with several hospitals). Groups can be added later as
   a parent of tenants without changing tenant isolation.
2. The mobile app stays a marketplace across all hospitals; each hospital keeps its own patient record.
3. Currency BDT and time zone Asia/Dhaka by default, per tenant.
4. AI provider: Anthropic Claude, with keys configured by the platform or per hospital.
5. SMS/WhatsApp: provider-agnostic; credentials for a Bangladeshi SMS gateway and WhatsApp Cloud API are added in settings.
