"""Business rules: slot generation, booking, cancellation."""
import sqlite3
from datetime import datetime, timedelta

from .errors import ApiError

DT_FORMAT = "%Y-%m-%dT%H:%M"


def fmt_iso(dt):
    return dt.strftime(DT_FORMAT)


def parse_dt(value):
    try:
        return datetime.strptime(value, DT_FORMAT)
    except (TypeError, ValueError):
        raise ApiError(400, "datetime must look like YYYY-MM-DDTHH:MM")


def parse_date(value, field="date"):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ApiError(400, f"{field} must look like YYYY-MM-DD")


def parse_hhmm(value):
    try:
        return datetime.strptime(value, "%H:%M").time()
    except (TypeError, ValueError):
        raise ApiError(400, "Times must look like HH:MM")


def _overlaps(start_a, end_a, start_b, end_b):
    return start_a < end_b and start_b < end_a


# ---------------------------------------------------------------- slots
def generate_slots(db, doctor_id, start_date, end_date, slot_minutes):
    """All slots of a doctor between two dates, each marked 'available' or 'booked'."""
    rules = db.execute(
        "SELECT weekday, start_time, end_time FROM availability WHERE doctor_id = ? ORDER BY start_time",
        (doctor_id,),
    ).fetchall()
    by_weekday = {}
    for r in rules:
        by_weekday.setdefault(r["weekday"], []).append(r)

    booked = {
        r["datetime"]: r
        for r in db.execute(
            """SELECT a.id, a.datetime, a.patient_id, p.name AS patient_name, p.phone AS patient_phone
               FROM appointments a JOIN users p ON p.id = a.patient_id
               WHERE a.doctor_id = ? AND a.datetime >= ? AND a.datetime < ?""",
            (doctor_id, start_date.isoformat(), (end_date + timedelta(days=1)).isoformat()),
        )
    }

    slots = {}
    step = timedelta(minutes=slot_minutes)
    day = start_date
    while day <= end_date:
        for rule in by_weekday.get(day.weekday(), []):
            cur = datetime.combine(day, parse_hhmm(rule["start_time"]))
            end = datetime.combine(day, parse_hhmm(rule["end_time"]))
            while cur + step <= end:
                key = fmt_iso(cur)
                slots[key] = {"datetime": key, "end": fmt_iso(cur + step), "status": "available"}
                cur += step
        day += timedelta(days=1)

    for key, appt in booked.items():
        slot = slots.get(key) or {
            "datetime": key,
            "end": fmt_iso(parse_dt(key) + step),
        }
        slot.update(
            status="booked",
            appointment_id=appt["id"],
            patient_id=appt["patient_id"],
            patient_name=appt["patient_name"],
            patient_phone=appt["patient_phone"],
        )
        slots[key] = slot
    return [slots[k] for k in sorted(slots)]


def is_valid_slot(db, doctor_id, dt, slot_minutes):
    """The requested start time must sit on the doctor's slot grid inside a working window."""
    rules = db.execute(
        "SELECT start_time, end_time FROM availability WHERE doctor_id = ? AND weekday = ?",
        (doctor_id, dt.weekday()),
    ).fetchall()
    for r in rules:
        start = datetime.combine(dt.date(), parse_hhmm(r["start_time"]))
        end = datetime.combine(dt.date(), parse_hhmm(r["end_time"]))
        offset = (dt - start).total_seconds() / 60
        if dt >= start and dt + timedelta(minutes=slot_minutes) <= end and offset % slot_minutes == 0:
            return True
    return False


# ------------------------------------------------------------- booking
def book_appointment(db, cfg, patient, doctor_id, dt_value, now=None):
    now = now or datetime.now()
    dt = parse_dt(dt_value)
    slot_minutes = cfg["SLOT_MINUTES"]
    end = dt + timedelta(minutes=slot_minutes)

    doctor = db.execute("SELECT id, name FROM users WHERE id = ? AND role = 'doctor'", (doctor_id,)).fetchone()
    if not doctor:
        raise ApiError(404, "Doctor not found.")
    if dt <= now:
        raise ApiError(400, "You cannot book a time in the past.")
    if not is_valid_slot(db, doctor["id"], dt, slot_minutes):
        raise ApiError(400, "That time is not an available slot for this doctor.")

    week_start = dt.date() - timedelta(days=dt.weekday())
    week_end = week_start + timedelta(days=7)

    # BEGIN IMMEDIATE takes the write lock, so the checks below and the INSERT are one atomic unit.
    db.execute("BEGIN IMMEDIATE")
    try:
        _assert_no_overlap(db, "doctor_id", doctor["id"], dt, end,
                           "This doctor is already booked for that time.")
        _assert_no_overlap(db, "patient_id", patient["id"], dt, end,
                           "You already have another appointment at that time.")

        used = db.execute(
            "SELECT COUNT(*) FROM appointments WHERE patient_id = ? AND doctor_id = ? "
            "AND datetime >= ? AND datetime < ?",
            (patient["id"], doctor["id"], week_start.isoformat(), week_end.isoformat()),
        ).fetchone()[0]
        if used >= cfg["MAX_WEEKLY_PER_DOCTOR"]:
            raise ApiError(409, f"You can book at most {cfg['MAX_WEEKLY_PER_DOCTOR']} "
                                f"appointments per week with the same doctor.")

        try:
            cur = db.execute(
                "INSERT INTO appointments (doctor_id, patient_id, datetime, duration_min) VALUES (?, ?, ?, ?)",
                (doctor["id"], patient["id"], fmt_iso(dt), slot_minutes),
            )
        except sqlite3.IntegrityError:  # UNIQUE (doctor_id, datetime)
            raise ApiError(409, "Sorry, that slot was just taken. Please pick another one.")
        appt_id = cur.lastrowid
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise
    return appt_id


def _assert_no_overlap(db, column, user_id, start, end, message):
    # column is one of two hard-coded names (never user input)
    assert column in ("doctor_id", "patient_id")
    rows = db.execute(
        f"SELECT datetime, duration_min FROM appointments WHERE {column} = ? AND datetime > ? AND datetime < ?",
        (user_id, fmt_iso(start - timedelta(days=1)), fmt_iso(end + timedelta(days=1))),
    ).fetchall()
    for r in rows:
        other_start = parse_dt(r["datetime"])
        other_end = other_start + timedelta(minutes=r["duration_min"])
        if _overlaps(start, end, other_start, other_end):
            raise ApiError(409, message)


# --------------------------------------------------------- cancellation
def cancel_appointment(db, cfg, user, appt_id, reason=None, now=None):
    now = now or datetime.now()
    appt = db.execute(
        """SELECT a.*, d.name AS doctor_name, p.name AS patient_name
           FROM appointments a
           JOIN users d ON d.id = a.doctor_id
           JOIN users p ON p.id = a.patient_id
           WHERE a.id = ?""",
        (appt_id,),
    ).fetchone()
    if not appt:
        raise ApiError(404, "Appointment not found.")

    allowed = (
        user["role"] == "admin"
        or (user["role"] == "patient" and appt["patient_id"] == user["id"])
        or (user["role"] == "doctor" and appt["doctor_id"] == user["id"])
    )
    if not allowed:
        raise ApiError(403, "You cannot cancel this appointment.")

    dt = parse_dt(appt["datetime"])
    hours_before = (dt - now).total_seconds() / 3600
    if dt <= now:
        raise ApiError(400, "This appointment has already started or passed.")
    if user["role"] != "admin" and hours_before < cfg["CANCEL_MIN_HOURS"]:
        raise ApiError(400, f"Appointments can only be cancelled at least "
                            f"{cfg['CANCEL_MIN_HOURS']} hours before the start time.")

    reason = (reason or "").strip()[:500] or None
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute(
            """INSERT INTO cancellation_logs
               (appointment_id, doctor_id, doctor_name, patient_id, patient_name, appointment_datetime,
                cancelled_by_id, cancelled_by_name, cancelled_by_role, cancelled_at, hours_before, reason)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (appt["id"], appt["doctor_id"], appt["doctor_name"], appt["patient_id"], appt["patient_name"],
             appt["datetime"], user["id"], user["name"], user["role"],
             now.strftime("%Y-%m-%d %H:%M:%S"), round(hours_before, 2), reason),
        )
        db.execute("DELETE FROM appointments WHERE id = ?", (appt["id"],))
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def serialize_appointment(row, role, cfg, now=None):
    now = now or datetime.now()
    dt = parse_dt(row["datetime"])
    hours_left = (dt - now).total_seconds() / 3600
    upcoming = dt > now
    return {
        "id": row["id"],
        "datetime": row["datetime"],
        "end": fmt_iso(dt + timedelta(minutes=row["duration_min"])),
        "doctor_id": row["doctor_id"],
        "doctor_name": row["doctor_name"],
        "specialty": row["specialty"],
        "patient_id": row["patient_id"],
        "patient_name": row["patient_name"],
        "status": "upcoming" if upcoming else "past",
        "cancellable": upcoming and (role == "admin" or hours_left >= cfg["CANCEL_MIN_HOURS"]),
    }
