# Smart Health Appointment Booking System

Real-time, conflict-free doctor appointment booking.
Backend: **Python + Flask + SQLite** (only dependency: Flask). Frontend: plain HTML/CSS/JS (no build step, no CDN).

## Run in VS Code

1. Install **Python 3.9+** and open this folder in VS Code (`File > Open Folder`).
2. Open the terminal (`Ctrl+``) and run:

   ```bash
   python -m venv .venv
   # Windows:        .venv\Scripts\activate
   # macOS / Linux:  source .venv/bin/activate
   pip install -r requirements.txt
   python run.py
   ```
3. Open <http://127.0.0.1:5000>.
   (Or press **F5** and choose *Run Smart Health Booking*; select the `.venv` interpreter with `Ctrl+Shift+P > Python: Select Interpreter`.)

Run the tests: `python -m unittest -v` (or F5 > *Run tests*).

## Demo accounts (created automatically on first start)

| Role    | Email                  | Password    |
|---------|------------------------|-------------|
| Patient | patient@example.com    | Patient@123 |
| Doctor  | dr.rao@clinic.com      | Doctor@123  |
| Doctor  | dr.smith@clinic.com    | Doctor@123  |
| Admin   | admin@clinic.com       | Admin@123   |

New patients can register from the login screen. Admins add doctors (Admin tab); doctors/admins edit working hours.
Delete `data/clinic.db` to reset everything.

## How each requirement is met

| Requirement | Implementation |
|---|---|
| No overlapping doctor bookings | `UNIQUE (doctor_id, datetime)` in `appointments` **plus** an overlap check inside a `BEGIN IMMEDIATE` transaction (`clinic/services.py`). Race-tested with concurrent requests. A patient also can't hold two overlapping appointments. |
| SMS / email reminders 24h before | Background thread (`clinic/reminders.py`) runs every minute, sends each reminder exactly once (`reminder_sent` flag claimed atomically). Email via SMTP, SMS via Twilio; without credentials it is *simulated* (console + Admin > Reminders table). Configure in `.env` (see `.env.example`). |
| Cancel ≥ 6h before | Enforced server-side in `cancel_appointment` (admin may override). UI hides/disables cancel when too late. |
| Max 2 / doctor / week | Counted per patient, per doctor, per Monday–Sunday week. |
| Role-based auth | Signed, expiring tokens; `@require_auth('admin')` etc. on every endpoint. |
| Cancellation audit log | Cancelling copies a full snapshot (who, when, hours before, reason) into `cancellation_logs`, then frees the slot. Admin > Cancellation audit log. |
| Calendar day/week/month | `static/app.js` – toggle, prev/next/today, click a month day to drill in. |
| Patients see only available slots | `/api/slots` strips booked slots for patients (plus their own bookings are shown in blue). Doctors/admins get booked + available with patient names. |

## Project layout

```
run.py                 entry point
clinic/                Flask package (config, db, auth, services, routes, reminders, notifications, seed)
clinic/static/         index.html, style.css, app.js
tests/test_app.py      14 automated tests
data/                  SQLite database is created here
```

Notes: times are stored as local clinic time (`YYYY-MM-DDTHH:MM`), slots are 30 minutes (`SLOT_MINUTES` in `clinic/config.py`).
Set a strong `SECRET_KEY` in `.env` before any real deployment, and use a production WSGI server (e.g. gunicorn/waitress).
