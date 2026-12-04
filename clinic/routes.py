import re
import sqlite3
from datetime import datetime, timedelta

from flask import Blueprint, current_app, g, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

from . import services
from .auth import make_token, require_auth
from .db import get_db
from .errors import ApiError
from .seed import add_user, set_default_availability

bp = Blueprint("api", __name__, url_prefix="/api")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^\+?[0-9][0-9\- ]{6,14}$")
MAX_RANGE_DAYS = 62


def json_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def clean_user_fields(data, need_password=True):
    name = str(data.get("name", "")).strip()
    email = str(data.get("email", "")).strip().lower()
    phone = str(data.get("phone", "") or "").strip()
    password = str(data.get("password", ""))
    if not name or len(name) > 100:
        raise ApiError(400, "Name is required (max 100 characters).")
    if not EMAIL_RE.match(email):
        raise ApiError(400, "A valid email is required.")
    if phone and not PHONE_RE.match(phone):
        raise ApiError(400, "Phone must be 7-15 digits, optionally starting with +.")
    if need_password and len(password) < 6:
        raise ApiError(400, "Password must be at least 6 characters.")
    return name, email, phone or None, password


# ------------------------------------------------------------------ auth
@bp.post("/auth/register")
def register():
    name, email, phone, password = clean_user_fields(json_body())
    db = get_db()
    try:
        user_id = add_user(db, name, email, password, "patient", phone=phone)
    except sqlite3.IntegrityError:
        raise ApiError(409, "An account with this email already exists.")
    return jsonify(token=make_token(user_id), user=_public_user(db, user_id)), 201


@bp.post("/auth/login")
def login():
    data = json_body()
    email = str(data.get("email", "")).strip().lower()
    row = get_db().execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if not row or not check_password_hash(row["password_hash"], str(data.get("password", ""))):
        raise ApiError(401, "Incorrect email or password.")
    return jsonify(token=make_token(row["id"]), user=_public_user(get_db(), row["id"]))


def _public_user(db, user_id):
    row = db.execute("SELECT id, name, email, phone, role, specialty FROM users WHERE id = ?", (user_id,)).fetchone()
    return dict(row)


@bp.get("/me")
@require_auth()
def me():
    return jsonify(user=g.user)


# --------------------------------------------------------------- doctors
@bp.get("/doctors")
@require_auth()
def list_doctors():
    rows = get_db().execute(
        "SELECT id, name, specialty FROM users WHERE role = 'doctor' ORDER BY name"
    ).fetchall()
    return jsonify(doctors=[dict(r) for r in rows])


@bp.get("/availability")
@require_auth("doctor", "admin")
def get_availability():
    doctor_id = _target_doctor_id()
    rows = get_db().execute(
        "SELECT weekday, start_time, end_time FROM availability WHERE doctor_id = ? ORDER BY weekday, start_time",
        (doctor_id,),
    ).fetchall()
    return jsonify(doctor_id=doctor_id, rules=[dict(r) for r in rows])


@bp.put("/availability")
@require_auth("doctor", "admin")
def put_availability():
    data = json_body()
    doctor_id = _target_doctor_id(data.get("doctor_id"))
    rules = data.get("rules")
    if not isinstance(rules, list) or len(rules) > 50:
        raise ApiError(400, "rules must be a list.")
    clean = []
    for rule in rules:
        try:
            weekday = int(rule.get("weekday"))
        except (TypeError, ValueError, AttributeError):
            raise ApiError(400, "Each rule needs a weekday (0=Monday ... 6=Sunday).")
        if not 0 <= weekday <= 6:
            raise ApiError(400, "weekday must be between 0 and 6.")
        start, end = str(rule.get("start_time")), str(rule.get("end_time"))
        if services.parse_hhmm(start) >= services.parse_hhmm(end):
            raise ApiError(400, "Start time must be before end time.")
        clean.append((weekday, start, end))
    clean.sort()
    for (d1, _s1, e1), (d2, s2, _e2) in zip(clean, clean[1:]):
        if d1 == d2 and s2 < e1:
            raise ApiError(400, "Working windows on the same day must not overlap.")

    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute("DELETE FROM availability WHERE doctor_id = ?", (doctor_id,))
        for weekday, start, end in clean:
            db.execute(
                "INSERT INTO availability (doctor_id, weekday, start_time, end_time) VALUES (?, ?, ?, ?)",
                (doctor_id, weekday, start, end),
            )
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise
    return jsonify(ok=True)


def _target_doctor_id(requested=None):
    if g.user["role"] == "doctor":
        return g.user["id"]
    requested = requested if requested is not None else request.args.get("doctor_id")
    try:
        requested = int(requested)
    except (TypeError, ValueError):
        raise ApiError(400, "doctor_id is required.")
    if not get_db().execute("SELECT 1 FROM users WHERE id = ? AND role = 'doctor'", (requested,)).fetchone():
        raise ApiError(404, "Doctor not found.")
    return requested


# ----------------------------------------------------------------- slots
@bp.get("/slots")
@require_auth()
def list_slots():
    """Patients: only free future slots. Doctors (own) and admins: booked + available."""
    role = g.user["role"]
    doctor_id = g.user["id"] if role == "doctor" else _target_doctor_id()
    start = services.parse_date(request.args.get("start"), "start")
    end = services.parse_date(request.args.get("end", request.args.get("start")), "end")
    if end < start or (end - start).days > MAX_RANGE_DAYS:
        raise ApiError(400, f"Choose a date range of at most {MAX_RANGE_DAYS} days.")

    slots = services.generate_slots(get_db(), doctor_id, start, end, current_app.config["SLOT_MINUTES"])
    if role == "patient":
        now = services.fmt_iso(datetime.now())
        slots = [
            {"datetime": s["datetime"], "end": s["end"], "status": "available"}
            for s in slots
            if s["status"] == "available" and s["datetime"] > now
        ]
    return jsonify(doctor_id=doctor_id, slots=slots)


# ----------------------------------------------------------- appointments
@bp.post("/appointments")
@require_auth("patient")
def create_appointment():
    data = json_body()
    try:
        doctor_id = int(data.get("doctor_id"))
    except (TypeError, ValueError):
        raise ApiError(400, "doctor_id is required.")
    appt_id = services.book_appointment(
        get_db(), current_app.config, g.user, doctor_id, data.get("datetime")
    )
    return jsonify(id=appt_id, message="Appointment booked."), 201


@bp.get("/appointments")
@require_auth()
def list_appointments():
    role, uid = g.user["role"], g.user["id"]
    where, params = "", ()
    if role == "patient":
        where, params = "WHERE a.patient_id = ?", (uid,)
    elif role == "doctor":
        where, params = "WHERE a.doctor_id = ?", (uid,)
    rows = get_db().execute(
        f"""SELECT a.id, a.datetime, a.duration_min, a.doctor_id, a.patient_id,
                   d.name AS doctor_name, d.specialty, p.name AS patient_name
            FROM appointments a
            JOIN users d ON d.id = a.doctor_id
            JOIN users p ON p.id = a.patient_id
            {where} ORDER BY a.datetime""",
        params,
    ).fetchall()
    now = datetime.now()
    cfg = current_app.config
    return jsonify(appointments=[services.serialize_appointment(r, role, cfg, now) for r in rows])


@bp.delete("/appointments/<int:appt_id>")
@require_auth()
def cancel_appointment(appt_id):
    services.cancel_appointment(get_db(), current_app.config, g.user, appt_id, json_body().get("reason"))
    return jsonify(message="Appointment cancelled.")


# ----------------------------------------------------------------- admin
@bp.post("/admin/doctors")
@require_auth("admin")
def create_doctor():
    data = json_body()
    name, email, phone, password = clean_user_fields(data)
    specialty = str(data.get("specialty", "")).strip()[:100] or None
    db = get_db()
    try:
        doctor_id = add_user(db, name, email, password, "doctor", phone=phone, specialty=specialty)
    except sqlite3.IntegrityError:
        raise ApiError(409, "An account with this email already exists.")
    set_default_availability(db, doctor_id)
    return jsonify(id=doctor_id), 201


@bp.get("/admin/users")
@require_auth("admin")
def admin_users():
    rows = get_db().execute(
        "SELECT id, name, email, phone, role, specialty, created_at FROM users ORDER BY role, name"
    ).fetchall()
    return jsonify(users=[dict(r) for r in rows])


@bp.get("/admin/cancellations")
@require_auth("admin")
def admin_cancellations():
    rows = get_db().execute("SELECT * FROM cancellation_logs ORDER BY id DESC LIMIT 500").fetchall()
    return jsonify(logs=[dict(r) for r in rows])


@bp.get("/admin/notifications")
@require_auth("admin")
def admin_notifications():
    rows = get_db().execute("SELECT * FROM notifications ORDER BY id DESC LIMIT 200").fetchall()
    return jsonify(notifications=[dict(r) for r in rows])
