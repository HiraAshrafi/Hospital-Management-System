# Hospital Management System — Admin Panel

| Part     | Stack                                              | Folder      |
|----------|----------------------------------------------------|-------------|
| Frontend | Next.js 16 (App Router, React 19, TypeScript, Tailwind CSS 4) | `frontend/` |
| Backend  | Django 6 + Django REST Framework + SimpleJWT        | `backend/`  |
| Database | PostgreSQL 18 (default here) or MySQL, chosen in `backend/.env` | —           |

## 1. Backend

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env            # set DJANGO_SECRET_KEY, DB_ENGINE and database credentials (see "Database" below)

.venv/bin/python hospital_management_system.py migrate
.venv/bin/python hospital_management_system.py seed_demo          # dev admin + users + demo hospitals/requests + departments/doctors/patients/appointments (optional)
# or: .venv/bin/python hospital_management_system.py createsuperuser

.venv/bin/python hospital_management_system.py runserver 8000
```

Dev admin created by `seed_demo`: **admin@hospitalmanagementsystem.com / Admin@12345** (change it before any shared deployment).

### Database

`DB_ENGINE` in `backend/.env` picks the database: `postgresql` or `mysql`. A `DATABASE_URL`
(e.g. `postgresql://user:password@host:5432/dbname?sslmode=require` from Neon, Supabase, Render or Railway) overrides both.

**PostgreSQL (macOS, Homebrew)**

```bash
brew install postgresql@18 && brew services start postgresql@18
/opt/homebrew/opt/postgresql@18/bin/psql -h 127.0.0.1 -d postgres \
  -c "CREATE ROLE islamic_journey LOGIN CREATEDB PASSWORD 'choose-a-password';" \
  -c "CREATE DATABASE islamic_journey OWNER islamic_journey;"
```

Then in `backend/.env`: `DB_ENGINE=postgresql`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`, `POSTGRES_PORT`
(`POSTGRES_SSLMODE=require` for hosted servers). `CREATEDB` is only needed to run the tests.

**MySQL**

```bash
mysql -u root -e "CREATE DATABASE IF NOT EXISTS hospital_management_system CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
```

Then `DB_ENGINE=mysql` and the `MYSQL_*` values.

**Moving data between them:** with the app pointed at the old database run
`.venv/bin/python hospital_management_system.py dumpdata --natural-foreign --exclude contenttypes --exclude auth.permission --exclude sessions -o data.json`,
switch `DB_ENGINE`, run `migrate`, then `loaddata data.json`. Delete `data.json` afterwards: it holds patient records and password hashes.

## 2. Frontend

```bash
cd frontend
npm install
cp .env.example .env.local      # NEXT_PUBLIC_API_URL=http://localhost:8000/api
npm run dev                     # http://localhost:3000
```

## API

All endpoints except login/refresh require `Authorization: Bearer <access>` from a staff (`is_staff`) user.

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/auth/login/` | Admin login → `access`, `refresh`, `user` (non-staff users are refused) |
| POST | `/api/auth/refresh/` | New access token |
| POST | `/api/auth/logout/` | Blacklist refresh token |
| GET/PATCH | `/api/auth/me/` | Current admin profile |
| POST | `/api/auth/change-password/` | Change own password |
| GET/POST | `/api/users/` | List (`?search=`, `?is_active=`, `?is_staff=`, `?page=`, `?page_size=`, `?ordering=`) / create |
| GET/PATCH/DELETE | `/api/users/{id}/` | Read / edit / delete |
| POST | `/api/users/{id}/toggle_active/` | Block / unblock |
| GET/POST | `/api/hospitals/` | List (`?search=`, `?hospital_type=`, `?emergency_available=`, `?is_active=`, `?country=`, `?city=`, `?ordering=`) / create |
| GET/PATCH/DELETE | `/api/hospitals/{id}/` | Read / edit / delete (deleting also deletes its requests) |
| POST | `/api/hospitals/{id}/remove_manager/` | Remove the assigned hospital manager |
| GET | `/api/hospital-requests/` | Review queue (`?status=pending\|approved\|rejected`, `?type=manager\|new_hospital`, `?hospital=`, `?search=`) |
| GET/DELETE | `/api/hospital-requests/{id}/` | Read / delete a management request |
| POST | `/api/hospital-requests/{id}/approve/` | Body `{"note": ""}` optional. Assigns the requester as manager and activates new hospitals |
| POST | `/api/hospital-requests/{id}/reject/` | Body `{"note": ""}` optional |
| GET/POST | `/api/departments/` | List (`?search=`, `?is_active=`) / create. Each row has `doctor_count` and `head_info` |
| GET/PATCH/DELETE | `/api/departments/{id}/` | Read / edit (`head` must be a doctor in the department) / delete (doctors are kept, unassigned) |
| GET/POST | `/api/doctors/` | List (`?search=`, `?department=`, `?is_active=`, `?gender=`, `?ordering=`) / create. `upcoming_appointments` per doctor |
| GET/PATCH/DELETE | `/api/doctors/{id}/` | Read / edit / delete (refused when the doctor has appointment history; mark unavailable instead) |
| GET/POST | `/api/patients/` | List (`?search=` name/ID/phone/city, `?gender=`, `?blood_group=`, `?ordering=-last_visit`) / create. Patient ID (`PT000123`) is assigned automatically |
| GET/PATCH/DELETE | `/api/patients/{id}/` | Read / edit / delete (also deletes their appointments) |
| GET/POST | `/api/appointments/` | List (`?when=today\|upcoming\|past\|week`, `?date_from=`, `?date_to=`, `?status=`, `?type=`, `?doctor=`, `?department=`, `?patient=`, `?search=`) / book |
| GET/PATCH/DELETE | `/api/appointments/{id}/` | Read / edit or change `status` / delete. Booking checks the doctor's working days, shift hours and double-booking; `fee` defaults to the doctor's fee |
| GET | `/api/map/` | Hospitals and doctors with a map position within `?radius_km=` (default 25, max 500) of Dhaka centre (or `?lat=&lng=`), nearest first; `?search=`, `?department=`; counts of records with no position |
| GET/POST | `/api/ambulances/` | Fleet list (`?status=`, `?type=`, `?search=` vehicle/driver) / add (empty rates → suggested rates for the type) |
| GET/PATCH/DELETE | `/api/ambulances/{id}/` | Read (includes `tracking_token`) / edit / delete (refused when it has trip history) |
| POST | `/api/ambulances/{id}/regenerate_token/` | New device token; the old one stops working |
| POST | `/api/ambulances/{id}/location/` | Set position by hand `{"latitude", "longitude"}` |
| GET | `/api/ambulances/drivers/` | Driver table: rate card, price for `?quote_km=`, and trips / km / revenue / average fare for `?period=today\|7d\|30d\|all`; `?search=`, `?type=`, `?status=`; summary totals |
| GET | `/api/ambulances/live/` | Live snapshot for the tracking screen: positions, signal, routes driven, active trips with ETA, today's stats |
| GET | `/api/ambulances/quote/` | `?pickup_lat=&pickup_lng=` → nearest hospitals; add `&hospital=` or `&destination_lat=&destination_lng=` → available ambulances ranked by ETA with fare breakdown |
| GET/POST | `/api/ambulance-trips/` | Trips (`?active=true`, `?status=`, `?ambulance=`, `?period=`, `?date_from=`, `?date_to=`, `?search=`, `?ordering=-distance_km`) / dispatch (fare and distance are computed by the server) |
| POST | `/api/ambulance-trips/{id}/advance/` | Heading to pickup → patient on board → completed (optional `{"final_fare"}`) |
| POST | `/api/ambulance-trips/{id}/cancel/` | Cancel an active trip; the ambulance becomes available |
| POST | `/api/tracking/ping/` | **Driver device**, no login: header `X-Tracking-Token`, body `{"latitude", "longitude", "speed_kmh"}` |
| GET | `/api/dashboard/stats/` | Hospital KPIs (patients, appointments, doctors on duty, revenue vs same days last month), 6-month visits, visits by department, today's schedule, doctors on duty, recent patients, plus hospital-network counts |

Django's built-in admin is at `/django-admin/`.

## Project layout

```
backend/
  config/          settings (PostgreSQL/MySQL, JWT, CORS from .env), urls, pagination
  accounts/        custom User (email login), auth + user-management API, seed_demo command
  dashboard/       stats endpoint
  hospitals/       Hospital + HospitalRequest models, admin API, seed_hospitals command
  hms/             Department, Doctor, Patient, Appointment models, API, dashboard stats, map endpoint, seed_hms + seed_map commands
  ambulances/      Ambulance, AmbulanceTrip, LocationPing; pricing.py (fare/ETA rules), live/quote/dispatch API, device ping, seed + simulator
frontend/src/
  app/login/                 login page
  app/(admin)/dashboard|appointments|patients|doctors|departments|hospitals|requests|users|settings   admin pages
  components/hms/            patient/doctor/department/appointment forms, patient profile, charts, badges
  components/hospitals/       hospital form, facility detail panel, request review dialog
  lib/hms.ts                 labels, time/date/money formatting, CURRENCY symbol
  components/                AdminShell (auth guard), Sidebar, Topbar, ui.tsx (buttons, inputs, modal, table bits)
  context/AuthContext.tsx    session state
  lib/api.ts                 fetch wrapper with JWT + auto refresh
  app/globals.css            design tokens (colours, radius, sidebar width)
```

## Hospitals & management requests

The admin panel supports searching, filtering, adding, editing, reviewing, and removing hospital records. Hospital
profiles include type, phone/email, address, website/social links, services, specialties, emergency availability,
bed capacity, operating hours, directory status, and an assigned manager.

Manager requests and new-hospital submissions appear in **Hospital Requests**. Approving a request assigns its requester
as manager; approving a new-hospital submission also activates that hospital in the directory. Other pending requests
for the same hospital are closed when a manager is assigned.

The database migration renames existing masjid records and request records while preserving their IDs, contact and
address details, manager assignments, and review history. Newly seeded demo data uses hospital examples.
`seed_hospitals` is also run automatically by `seed_demo`.

## Hospital management (Departments, Doctors, Patients, Appointments)

- **Dashboard:** KPI cards with month-to-date trends, a patient-visits chart (stacked, with a table view), today's
  appointments with the next patient up, today's schedule, doctors on duty, visits by department, recent patients and
  a hospital-network summary.
- **Appointments:** Today / Upcoming / Past / All tabs, filters by status, department and doctor, one-click complete
  or cancel, and a booking form with patient search and doctor availability hints.
- **Patients:** searchable register with a profile panel (allergies, emergency contact, visit history, book from profile).
- **Doctors:** profile cards with working days, shift, fee and upcoming load. **Departments:** cards with head of
  department and doctor count.
- The top bar searches patients from any page; the bell shows today's waiting appointments and pending hospital requests.

"Today" is the server's date, set by `DJANGO_TIME_ZONE` in `backend/.env`. Fees display with `CURRENCY` in
`frontend/src/lib/hms.ts`. `seed_hms` creates 10 departments, 20 doctors, 90 patients and ~1,300 appointments, and
does nothing if departments already exist.

## Map

**Map** (sidebar, under Overview) opens on Dhaka with a 25 km ring. Red pins are hospitals and blue pins are doctors.
Each popup shows the doctor's designation, specialty, phone, chamber, hours, days and fee, or the hospital's
type, phone, address, emergency service and beds. The list beside the map is sorted nearest to Dhaka centre first.

- Click any empty spot to add a **hospital** or **doctor** there. The form opens with latitude and longitude filled in,
  plus city and country when the spot is in Dhaka.
- Hospitals and doctors have optional `latitude` / `longitude`. Doctors also have `designation` and `chamber`
  (practice location). Records without a position stay off the map; the panel shows how many.
- Map tiles come from OpenStreetMap (free, attribution shown). For heavy production use, switch the tile URL in
  `frontend/src/components/hms/MapView.tsx` to a tile provider with an API key.
- `seed_map` adds 17 fictional demo hospitals in Dhaka-area neighbourhoods and gives each doctor a designation,
  chamber and position. It only fills empty values, so it is safe to rerun.

## Live ambulance tracking

**Ambulances** (sidebar, under Overview) shows every ambulance live on a Dhaka map, refreshed every 5 seconds:
green = available, orange (pulsing) = on a trip, grey = off duty or no GPS signal for 2 minutes. Each pin shows the
driver's name and phone, speed, last update, base hospital and rates. Active trips draw the pickup (P), the hospital
(+), the leg still ahead and the route already driven.

**Dispatch:** *New dispatch* → click the patient's location → pick one of the nearest hospitals (or click any point)
→ choose from available ambulances ranked by arrival time, each with its fare → enter patient name and phone →
*Dispatch*. Trips then move *Heading to pickup → Patient on board → Completed* (the final fare can be adjusted).

**Pricing** (`backend/ambulances/pricing.py`, one place for every quote):
`road km = straight-line km × 1.3`; `fare = base fare + per-km rate × road km`, never below the minimum fare;
+20% from 22:00 to 06:00; rounded to ৳10. ETA uses 22 km/h average Dhaka traffic. Suggested rates per type
(base / per km / minimum): Basic 500/40/800, ALS 1000/60/1500, ICU 3000/120/5000, Freezer 1500/50/2000.
Each ambulance can have its own rates.

**Drivers & Fares** (sidebar) lists every driver with phone, vehicle, type, live status, rate card, the fare for any
distance you type in (worked out by the same pricing rules), and completed trips, km driven, revenue and average fare
for today, the last 7 or 30 days, or all time. Columns sort, totals are shown at the bottom, and **Export CSV**
downloads the table. The **Trip log** tab lists every trip with driver, patient, route, km and fare.

**Real GPS:** each ambulance has a secret tracking token (shown in its edit form). The driver's phone app or GPS
tracker sends `POST /api/tracking/ping/` with that token every 5–10 seconds. There is no driver app in this repo.

**Demo:** `seed_ambulances` adds 12 ambulances, 3 live trips and a week of history. To see them move without real
devices, run the simulator in its own terminal (Ctrl+C to stop):

```bash
cd backend && .venv/bin/python hospital_management_system.py simulate_ambulances   # --speedup 4 --dispatch-every 75
```

Without the simulator or real devices, ambulances show **No signal** after 2 minutes, as they would in real life.
For many viewers or second-by-second updates, replace polling with WebSockets (Django Channels).

## Mobile app API & documentation

The patient mobile app uses `/api/app/` (separate from the staff-only admin API). Full guide: **[docs/API.md](docs/API.md)**.

| What | Where |
|---|---|
| Interactive docs, mobile only (try requests in the browser) | http://localhost:8000/api/docs/mobile/ |
| Interactive docs, everything (admin + app) | http://localhost:8000/api/docs/ · ReDoc: `/api/redoc/` |
| OpenAPI files | `docs/openapi-mobile.yaml`, `docs/openapi.yaml` |
| Postman collection (saves tokens automatically) | `docs/postman/Hospital-Management-Mobile-API.postman_collection.json` |

Endpoints: register, login, refresh, logout, forgot password (emailed 6-digit code → verify → new password), change
password, account and medical profile, delete account; departments, doctors (nearby, free time slots), hospitals
(nearby); book / list / cancel appointments; ambulance fare estimate, request (nearest free ambulance), live tracking,
cancel; claim a hospital or add one that isn't listed.

```bash
cd backend
.venv/bin/python hospital_management_system.py export_api_docs   # regenerate docs/ after API changes
.venv/bin/python hospital_management_system.py test app_api      # mobile API tests
```

Password-reset emails print in the server console until SMTP is set in `backend/.env` (see `.env.example`).

## Design status

The admin panel and login use the **AshrafiTech** brand ("Smart Healthcare. Better Tomorrow.") and its colour code:
navy sidebar, blue = primary and patients, green = appointments and positive actions, red = ambulance and emergency,
purple = revenue. Colours, shadows and sidebar width live in `frontend/src/app/globals.css`, the font (Plus Jakarta
Sans) in `frontend/src/app/layout.tsx`, and the logo mark (an SVG redraw of the brand logo) in
`frontend/src/components/Brand.tsx`. To use the original logo file instead, replace `BrandMark` there.
