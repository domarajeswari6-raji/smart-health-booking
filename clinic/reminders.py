"""Automated reminders: every minute, notify patients whose appointment is within the next 24 hours."""
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta

from . import notifications
from .db import connect
from .services import fmt_iso, parse_dt


def send_due_reminders(db, cfg, now=None):
    """Send each reminder exactly once. Returns the number of appointments reminded."""
    now = (now or datetime.now()).replace(second=0, microsecond=0)
    horizon = now + timedelta(hours=cfg["REMINDER_HOURS"])
    rows = db.execute(
        """SELECT a.id, a.datetime, a.patient_id, d.name AS doctor_name,
                  p.name AS patient_name, p.email AS patient_email, p.phone AS patient_phone
           FROM appointments a
           JOIN users d ON d.id = a.doctor_id
           JOIN users p ON p.id = a.patient_id
           WHERE a.reminder_sent = 0 AND a.datetime > ? AND a.datetime <= ?""",
        (fmt_iso(now), fmt_iso(horizon)),
    ).fetchall()

    count = 0
    for r in rows:
        # Claim the row first so two workers can never send the same reminder twice.
        claimed = db.execute(
            "UPDATE appointments SET reminder_sent = 1 WHERE id = ? AND reminder_sent = 0", (r["id"],)
        ).rowcount
        if not claimed:
            continue
        when = parse_dt(r["datetime"]).strftime("%a %d %b %Y at %H:%M")
        text = (
            f"Hi {r['patient_name']}, reminder: you have an appointment with Dr. {r['doctor_name']} "
            f"on {when}. If you cannot attend, please cancel at least "
            f"{cfg['CANCEL_MIN_HOURS']} hours before the appointment."
        )
        channels = [("email", r["patient_email"],
                     lambda r=r, text=text: notifications.send_email(cfg, r["patient_email"], "Appointment reminder", text))]
        if r["patient_phone"]:
            channels.append(("sms", r["patient_phone"],
                             lambda r=r, text=text: notifications.send_sms(cfg, r["patient_phone"], text)))
        delivered = False
        for channel, recipient, sender in channels:
            try:
                status = sender()
                delivered = True
            except Exception as exc:  # noqa: BLE001 - log and continue with the other channel
                status = "failed"
                print(f"[REMINDER ERROR] {channel} to {recipient}: {exc}")
            db.execute(
                "INSERT INTO notifications (user_id, appointment_id, channel, recipient, message, status) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (r["patient_id"], r["id"], channel, recipient, text, status),
            )
        if delivered:
            count += 1
        else:  # every channel failed -> release the claim so we retry next minute
            db.execute("UPDATE appointments SET reminder_sent = 0 WHERE id = ?", (r["id"],))
    return count


def start_scheduler(app):
    cfg = dict(app.config)

    def loop():
        while True:
            try:
                with closing(connect(cfg["DATABASE"])) as db:
                    send_due_reminders(db, cfg)
            except Exception as exc:  # noqa: BLE001
                print(f"[SCHEDULER ERROR] {exc}")
            time.sleep(cfg["REMINDER_INTERVAL_SECONDS"])

    thread = threading.Thread(target=loop, name="reminder-scheduler", daemon=True)
    thread.start()
    return thread
