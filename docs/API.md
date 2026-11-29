# Hospital Management System — Mobile App API

API for the patient mobile app: accounts, doctors and hospitals, appointments, ambulance requests with live
tracking, and hospital manager requests.

| | |
|---|---|
| Base URL (local) | `http://localhost:8000/api/app/` |
| Interactive docs (try requests in the browser) | `http://localhost:8000/api/docs/mobile/` |
| All endpoints, incl. admin panel | `http://localhost:8000/api/docs/` · ReDoc: `/api/redoc/` |
| OpenAPI files | [`openapi-mobile.yaml`](openapi-mobile.yaml) (app) · [`openapi.yaml`](openapi.yaml) (everything) |
| Postman | [`postman/Hospital-Management-Mobile-API.postman_collection.json`](postman/Hospital-Management-Mobile-API.postman_collection.json) |

These files are generated from the code. After changing the API, regenerate them:

```bash
cd backend && .venv/bin/python hospital_management_system.py export_api_docs
```

---

## 1. Conventions

- **JSON** in and out. Send `Content-Type: application/json`. Profile photos use `multipart/form-data`.
- **Dates** `YYYY-MM-DD`, **times** `HH:MM` (responses may include seconds), **timestamps** ISO 8601 in UTC.
- **Money** is in Bangladeshi taka (BDT). Decimal strings like `"1100.00"`, or numbers in fare estimates.
- **Coordinates** are WGS84 decimal degrees (`latitude` 23.81, `longitude` 90.41).
- **Lists** are paginated:

  ```json
  { "count": 42, "next": "…?page=2", "previous": null, "results": [ … ] }
  ```

  Use `?page=` and `?page_size=` (default 10, max 100).
- **Errors** use a 4xx status with either a message or per-field messages:

  ```json
  { "detail": "Wrong email or password." }
  { "email": ["An account with this email already exists."], "password": ["This password is too common."] }
  ```

| Status | Meaning |
|---|---|
| 400 | Invalid input (see the message) |
| 401 | Missing, expired or invalid access token → refresh it, then retry once |
| 403 | Signed in, but not allowed (e.g. an app account calling an admin endpoint) |
| 404 | Not found, or not yours |
| 409 | No ambulance free right now |
| 429 | Too many attempts. Wait and retry (login/register 20/min, forgot-password 5/hour) |

---

## 2. Authentication

Register or log in to get two JWT tokens:

| Token | Lifetime | Use |
|---|---|---|
| `access` | 60 minutes | Header on every personal request: `Authorization: Bearer <access>` |
| `refresh` | 7 days | Get a new pair from `auth/refresh/`. Each refresh returns a **new** refresh token; the old one stops working. |

Recommended app logic: store both tokens securely (Keychain / Keystore). On a `401`, call `auth/refresh/` once.
If that also fails, send the user to the login screen.

Browsing doctors, hospitals, departments, slots and fare estimates works **without** logging in.

### Register — `POST auth/register/`

```json
{ "full_name": "Rahim Uddin", "email": "rahim@example.com", "phone": "+8801711000000",
  "gender": "male", "password": "Str0ng-pass!" }
```

`201 Created`, with the same response shape as login:

```json
{
  "access": "eyJhbGciOi…",
  "refresh": "eyJhbGciOi…",
  "user": { "id": 32, "email": "rahim@example.com", "full_name": "Rahim Uddin", "phone": "+8801711000000",
            "gender": "male", "country": "", "avatar": null, "date_joined": "2026-11-26T08:05:53Z" }
}
```

Passwords need at least 8 characters, and can't be all numbers, too common, or too close to the name or email.
`gender` is `male`, `female`, `other` or empty.

### Login — `POST auth/login/`

```json
{ "email": "rahim@example.com", "password": "Str0ng-pass!" }
```

`200` with tokens and user, or `400 {"detail": "Wrong email or password."}`.

### Refresh — `POST auth/refresh/`

```json
{ "refresh": "<refresh token>" }   →   { "access": "…", "refresh": "…" }
```

### Logout — `POST auth/logout/` 🔒

```json
{ "refresh": "<refresh token>" }   →   { "detail": "Logged out." }
```

### Forgot password (three screens)

```
1. POST auth/forgot-password/     {"email"}                       → code emailed (valid 15 min)
2. POST auth/verify-reset-code/   {"email", "code": "123456"}     → {"reset_token"}
3. POST auth/reset-password/      {"reset_token", "new_password"} → done; log in again
```

- Step 1 always answers `{"detail": "If an account exists for this email, a 6-digit code has been sent."}`, so the
  app can't reveal which emails are registered. Asking again sends a new code; only the newest code works.
- Step 2 returns `400 {"detail": "The code is wrong. 4 tries left."}` for a wrong code. After 5 wrong tries, or after
  15 minutes, the code stops working and the user must request a new one.
- Step 3 must happen within 10 minutes of step 2. A successful reset **signs the account out on every device**.
- In local development the email is printed in the Django server console instead of being sent. Set the SMTP values in
  `backend/.env` to send real email.

### Change password — `POST auth/change-password/` 🔒

```json
{ "current_password": "Str0ng-pass!", "new_password": "N3w-Str0ng-pass!" }
```

---

## 3. Profile 🔒

| Method & path | What it does |
|---|---|
| `GET me/` | The account (see `user` above) |
| `PATCH me/` | Update `full_name`, `phone`, `gender`, `country`; send `avatar` as a file with `multipart/form-data` |
| `DELETE me/` | Delete the account permanently. Body `{"password": "…"}` → `204`. Medical and trip records are kept without the link. |
| `GET me/patient/` | Medical profile; created from the account the first time |
| `PATCH me/patient/` | Update medical details |

Medical profile:

```json
{ "id": 92, "mrn": "PT000092", "first_name": "Rahim", "last_name": "Uddin", "gender": "male",
  "date_of_birth": "1990-05-01", "age": 36, "blood_group": "O+", "phone": "+8801711000000",
  "address": "House 7, Road 2", "city": "Dhaka", "emergency_contact_name": "Karim Uddin",
  "emergency_contact_phone": "+8801811000000", "allergies": "Penicillin", "medical_notes": "" }
```

`mrn` is the patient ID shown at the hospital. `blood_group` is one of `A+ A- B+ B- AB+ AB- O+ O-`.

---

## 4. Doctors & hospitals (public)

### Departments — `GET departments/`

Not paginated: `[{"id": 1, "name": "Cardiology", "code": "CARD", "description": "…", "location": "Block A, 3rd floor", "phone": "…", "doctor_count": 2}]`

### Doctors — `GET doctors/`

| Query | |
|---|---|
| `search` | Name, specialist, designation, chamber or department |
| `department`, `gender` | Filters |
| `lat`, `lng`, `radius_km` | Nearest first, within `radius_km` (default 25), adds `distance_km` |
| `ordering` | `first_name`, `experience_years`, `consultation_fee` (prefix `-` for descending) |

```json
{
  "id": 2, "full_name": "Mehjabin Begum", "gender": "female", "designation": "Associate Professor",
  "specialization": "Cardiologist", "qualification": "MBBS, FCPS (Cardiology)", "department": 1,
  "department_name": "Cardiology", "experience_years": 16, "consultation_fee": "1100.00",
  "available_days": ["sat", "sun", "mon", "tue", "thu"], "shift_start": "16:00:00", "shift_end": "21:00:00",
  "chamber": "Meridian Eye & ENT Hospital, Shyamoli", "latitude": "23.776100", "longitude": "90.364800",
  "phone": "+880 1850437352", "bio": "…", "distance_km": 5.1
}
```

`available_days` uses `sat sun mon tue wed thu fri`; an empty list means every day. Show the doctor as
"Dr. {full_name}". `GET doctors/{id}/` returns one doctor.

### Free time slots — `GET doctors/{id}/slots/?date=2026-11-28`

```json
{ "date": "2026-11-28", "works_this_day": true, "slot_minutes": 20,
  "slots": [ { "time": "16:00", "available": true }, { "time": "16:20", "available": false } ] }
```

A slot is unavailable when it's booked or already past. Days the doctor doesn't work return `works_this_day: false` and no slots.

### Hospitals — `GET hospitals/`

Query: `search` (name or place), `hospital_type`, `emergency_available=true`, `city`, plus `lat`, `lng` and `radius_km` as for doctors.

```json
{
  "id": 30, "name": "Lakeview Medical Center", "hospital_type": "general", "phone": "+880 2 51579951",
  "email": "info@lakeview.example.org", "address": "Gulshan, Dhaka, Dhaka Division, Bangladesh",
  "street": "Gulshan", "city": "Dhaka", "state": "Dhaka Division", "country": "Bangladesh",
  "website": "", "facebook": "", "twitter": "", "instagram": "", "other_platform": "", "other_link": "",
  "services": ["Outpatient care", "Laboratory", "Emergency care"], "specialties": ["Internal medicine", "Surgery"],
  "emergency_available": true, "bed_capacity": 300, "operating_hours": "24/7",
  "latitude": "23.792500", "longitude": "90.407800", "is_managed": false, "distance_km": 2.04
}
```

`hospital_type` is one of `general specialty teaching children maternity psychiatric clinic other`.
`is_managed: false` means "This hospital is currently unclaimed" (show **Claim The Hospital**).

---

## 5. Appointments 🔒

| Method & path | What it does |
|---|---|
| `GET appointments/?when=upcoming` | Today and later, soonest first (`when=past` for history; `status=` filter) |
| `POST appointments/` | Book |
| `GET appointments/{id}/` | One appointment |
| `POST appointments/{id}/cancel/` | Cancel (only while `can_cancel` is true) |

Book. Pick `date` and `time` from the doctor's free slots:

```json
{ "doctor": 2, "date": "2026-11-28", "time": "16:00", "type": "consultation", "reason": "Chest pain" }
```

`201`:

```json
{ "id": 1303, "doctor": { "id": 2, "full_name": "Mehjabin Begum", "designation": "Associate Professor",
    "specialization": "Cardiologist", "department_name": "Cardiology",
    "chamber": "Meridian Eye & ENT Hospital, Shyamoli", "phone": "+880 1850437352" },
  "date": "2026-11-28", "time": "16:00:00", "type": "consultation", "reason": "Chest pain",
  "status": "scheduled", "fee": "1100.00", "created_at": "2026-11-26T08:05:54Z", "can_cancel": true }
```

Rules (errors come back as `400` with a message):
- The time must be in the future, on a day the doctor works, inside their shift, and not already booked.
- An account can have at most 5 upcoming appointments.
- The fee is the doctor's consultation fee.

`type` is one of `consultation`, `follow_up`, `checkup` or `emergency`. `status` is one of `scheduled`, `completed`, `cancelled` or `no_show`.

---

## 6. Ambulance 🔒 (the estimate is public)

### Fare estimate — `GET ambulance/quote/`

1. `?pickup_lat=23.7577&pickup_lng=90.3897` returns `nearest_hospitals`, so the user can pick a destination.
2. Add `&hospital=29` (or `&destination_lat=…&destination_lng=…`) to get a fare and arrival time for each ambulance type.

```json
{
  "nearest_hospitals": [ { "id": 29, "name": "Summit Heart & Vascular Center", "address": "Panthapath, Dhaka…",
                           "emergency_available": true, "latitude": 23.751, "longitude": 90.387, "distance_km": 1.03 } ],
  "night_pricing": false, "trip_km": 1.03, "trip_minutes": 3,
  "options": [
    { "type": "basic",   "label": "Basic (BLS)",            "available": true,  "eta_minutes": 11, "fare": 800.0 },
    { "type": "als",     "label": "Advanced (ALS, oxygen)", "available": true,  "eta_minutes": 10, "fare": 1500.0 },
    { "type": "icu",     "label": "ICU ambulance",          "available": false, "eta_minutes": null, "fare": null },
    { "type": "freezer", "label": "Freezer van",            "available": true,  "eta_minutes": 25, "fare": 2000.0 }
  ]
}
```

How the fare is worked out:
- Fare = base fare + per-km rate × road km (road km ≈ 1.3 × straight-line distance).
- It's never below the minimum fare.
- There's a 20% surcharge from 22:00 to 06:00.
- It's rounded to ৳10.
- Arrival time assumes 22 km/h city traffic.

### Request — `POST ambulance/requests/`

```json
{ "pickup_lat": "23.757700", "pickup_lng": "90.389700", "pickup_address": "House 7, Road 2, Farmgate",
  "destination_hospital": 29, "ambulance_type": "als", "notes": "Needs oxygen, 3rd floor" }
```

- **Leave `ambulance_type` empty** to get the fastest ambulance of any type.
- **Defaults:** `patient_name` and `contact_phone` default to the account's name and phone. `contact_phone` is required if the account has no phone.
- **On success:** the nearest free ambulance is sent straight away, with a `201` response.
- **No ambulance free:** `409`.
- **One at a time:** only one active request per account is allowed.

### Track — `GET ambulance/requests/{id}/`

Poll every 5–10 seconds while `status` is active and move the ambulance marker:

```json
{
  "id": 75, "status": "dispatched", "status_label": "Heading to pickup",
  "ambulance": { "vehicle_no": "Dhaka Metro-Cha 16-3181", "type": "basic", "type_label": "Basic (BLS)",
                 "driver_name": "Rafiqul Islam", "driver_phone": "+880 1566255890",
                 "latitude": "23.751000", "longitude": "90.387000", "speed_kmh": "28.0", "last_seen_seconds": 5 },
  "patient_name": "Rahim Uddin", "contact_phone": "+8801711000000",
  "pickup_address": "House 7, Road 2, Farmgate", "pickup_lat": "23.757700", "pickup_lng": "90.389700",
  "destination_hospital": 29, "destination_address": "Summit Heart & Vascular Center",
  "destination_lat": "23.751000", "destination_lng": "90.387000",
  "distance_km": "1.03", "estimated_fare": "800.00", "fare_breakdown": { "base_fare": 500, "per_km_rate": 40, "distance_km": 1.03,
    "distance_charge": 41, "minimum_fare": 800, "minimum_applied": true, "night": false, "night_surcharge": 0, "total": 800 },
  "final_fare": null, "remaining_km": 0.95, "eta_minutes": 3, "can_cancel": true,
  "created_at": "2026-11-26T08:05:55Z", "picked_up_at": null, "completed_at": null, "cancelled_at": null
}
```

| `status` | Show |
|---|---|
| `dispatched` | "Heading to you". `eta_minutes` = time to the pickup |
| `picked_up` | "On the way to hospital". `eta_minutes` = time to the hospital |
| `completed` | Trip finished. `final_fare` is what was charged |
| `cancelled` | Cancelled |

If `last_seen_seconds` is above 120, the ambulance's GPS has gone quiet. Show its last known position.

`GET ambulance/requests/` lists past requests. `POST ambulance/requests/{id}/cancel/` works until pickup (`can_cancel`).

---

## 7. Hospital manager requests 🔒

This is the app's *Search Hospital → Hospital Details → Claim / Add manually → Success* flow.

| Screen | Call |
|---|---|
| Search Hospital | `GET hospitals/?search=…` |
| Hospital Details ("currently unclaimed") | `GET hospitals/{id}/` → `is_managed: false` |
| Claim The Hospital | `POST hospitals/{id}/claim/` `{"first_name", "last_name"}` |
| Can't find your hospital? Add it manually | `POST hospitals/submit/` (form below) |
| Success | the `201` response |
| My requests | `GET hospital-requests/` |

Add manually. These are the same fields as the app's information form; only `first_name` and `name` are required:

```json
{ "first_name": "Rahim", "last_name": "Uddin", "name": "Green Life Clinic", "phone": "+88029611111",
  "email": "info@greenlife.example.org", "street": "Road 7, Dhanmondi", "city": "Dhaka", "state": "Dhaka Division",
  "country": "Bangladesh", "website": "https://greenlife.example.org", "facebook": "https://facebook.com/greenlife",
  "twitter": "", "instagram": "", "other_platform": "youtube", "other_link": "https://youtube.com/@greenlife",
  "latitude": "23.746100", "longitude": "90.374200" }
```

- **Request record:** both calls return the request with `status: "pending"`.
- **Admin review:** an admin approves or rejects it in the admin panel.
- **New hospitals:** a submitted hospital stays out of search until its request is approved.
- **Other links:** `other_platform` is one of `youtube`, `tiktok`, `linkedin`, `whatsapp`, `telegram` or `other`, and is required when `other_link` is set.

```json
{ "id": 14, "type": "manager", "status": "pending",
  "hospital": { "id": 30, "name": "Lakeview Medical Center", "address": "Gulshan, Dhaka…", "is_active": true },
  "first_name": "Rahim", "last_name": "Uddin", "admin_note": "", "created_at": "2026-11-26T08:10:00Z", "reviewed_at": null }
```

`type` is `manager` (claim) or `new_hospital`. `status` is `pending`, `approved` or `rejected`, and `admin_note` explains a rejection.

---

## 8. Using the Postman collection

1. In Postman choose **Import** and pick `docs/postman/Hospital-Management-Mobile-API.postman_collection.json`.
2. Change the collection variable `base_url` if the server isn't `http://localhost:8000/api`.
3. Run **Auth → Login** (or **Register**). The tokens are saved and sent automatically on every other request.
4. To test forgot password: run *send code*, copy the code from the server console, run *verify code*, then *set new password*.

Path ids (`:id`) default to `1`. Change them to real ids from list responses.

---

## 9. Security notes for production

- Serve the API only over HTTPS. Set `DJANGO_DEBUG=False`, a strong `DJANGO_SECRET_KEY`, and real `DJANGO_ALLOWED_HOSTS`.
- Configure SMTP in `backend/.env` so reset codes are emailed.
- The docs pages are public in development. Restrict `SERVE_PERMISSIONS` in `SPECTACULAR_SETTINGS` (or remove the
  docs routes) before going live, if the API shouldn't be discoverable.
- Rate limits use Django's cache. With several server processes, use a shared cache such as Redis so the limits hold.
