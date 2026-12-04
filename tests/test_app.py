import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta

from clinic import create_app
from clinic.db import connect
from clinic.reminders import send_due_reminders
from clinic.services import fmt_iso


def next_weekday(min_days_ahead=10):
    d = datetime.now().date() + timedelta(days=min_days_ahead)
    while d.weekday() > 4:  # skip weekend (demo doctors work Mon-Fri)
        d += timedelta(days=1)
    return d


def slot(day, hhmm):
    return f"{day.isoformat()}T{hhmm}"


class BookingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app({"DATABASE": os.path.join(self.tmp.name, "t.db"), "TESTING": True})
        self.client = self.app.test_client()
        self.doc1 = self.login("dr.rao@clinic.com", "Doctor@123")
        self.doc2 = self.login("dr.smith@clinic.com", "Doctor@123")
        self.admin = self.login("admin@clinic.com", "Admin@123")
        self.p1 = self.login("patient@example.com", "Patient@123")
        self.p2 = self.register("Second Patient", "p2@example.com")
        self.day = next_weekday()

    def tearDown(self):
        self.tmp.cleanup()

    # helpers
    def login(self, email, password):
        r = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(r.status_code, 200, r.json)
        return {"Authorization": "Bearer " + r.json["token"], "id": r.json["user"]["id"]}

    def register(self, name, email):
        r = self.client.post("/api/auth/register", json={"name": name, "email": email, "password": "secret1"})
        self.assertEqual(r.status_code, 201, r.json)
        return {"Authorization": "Bearer " + r.json["token"], "id": r.json["user"]["id"]}

    def h(self, who):
        return {"Authorization": who["Authorization"]}

    def book(self, who, doctor, hhmm, day=None):
        return self.client.post("/api/appointments", headers=self.h(who),
                                json={"doctor_id": doctor["id"], "datetime": slot(day or self.day, hhmm)})

    def raw_insert(self, doctor, patient, dt):
        conn = connect(self.app.config["DATABASE"])
        cur = conn.execute("INSERT INTO appointments (doctor_id, patient_id, datetime, duration_min) VALUES (?,?,?,30)",
                           (doctor["id"], patient["id"], fmt_iso(dt)))
        conn.close()
        return cur.lastrowid

    # --- constraints
    def test_double_booking_rejected(self):
        self.assertEqual(self.book(self.p1, self.doc1, "09:00").status_code, 201)
        r = self.book(self.p2, self.doc1, "09:00")
        self.assertEqual(r.status_code, 409)

    def test_unique_constraint_enforced_by_database(self):
        self.raw_insert(self.doc1, self.p1, datetime.combine(self.day, datetime.min.time()) + timedelta(hours=9))
        with self.assertRaises(sqlite3.IntegrityError):
            self.raw_insert(self.doc1, self.p2, datetime.combine(self.day, datetime.min.time()) + timedelta(hours=9))

    def test_patient_cannot_be_in_two_places_at_once(self):
        self.assertEqual(self.book(self.p1, self.doc1, "10:00").status_code, 201)
        self.assertEqual(self.book(self.p1, self.doc2, "10:00").status_code, 409)

    def test_max_two_per_doctor_per_week(self):
        self.assertEqual(self.book(self.p1, self.doc1, "09:00").status_code, 201)
        self.assertEqual(self.book(self.p1, self.doc1, "09:30").status_code, 201)
        r = self.book(self.p1, self.doc1, "10:00")
        self.assertEqual(r.status_code, 409)
        self.assertIn("at most 2", r.json["error"])
        # another doctor is still fine
        self.assertEqual(self.book(self.p1, self.doc2, "10:00").status_code, 201)

    def test_rejects_past_and_invalid_slots(self):
        past = (datetime.now() - timedelta(days=1)).date()
        self.assertEqual(self.book(self.p1, self.doc1, "09:00", day=past).status_code, 400)
        self.assertEqual(self.book(self.p1, self.doc1, "09:10").status_code, 400)   # off the 30-min grid
        self.assertEqual(self.book(self.p1, self.doc1, "13:00").status_code, 400)   # lunch break
        self.assertEqual(self.book(self.p1, self.doc1, "garbage").status_code, 400)

    def test_concurrent_requests_only_one_wins(self):
        import threading
        patients = [self.p1, self.p2, self.register("P3", "p3@example.com"), self.register("P4", "p4@example.com")]
        results = []

        def attempt(who):
            client = self.app.test_client()
            r = client.post("/api/appointments", headers=self.h(who),
                            json={"doctor_id": self.doc1["id"], "datetime": slot(self.day, "15:00")})
            results.append(r.status_code)

        threads = [threading.Thread(target=attempt, args=(p,)) for p in patients]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(results), [201, 409, 409, 409])

    # --- cancellation
    def test_cancel_requires_six_hours_notice(self):
        soon = self.raw_insert(self.doc1, self.p1, datetime.now() + timedelta(hours=3))
        r = self.client.delete(f"/api/appointments/{soon}", headers=self.h(self.p1))
        self.assertEqual(r.status_code, 400)
        later = self.raw_insert(self.doc1, self.p1, datetime.now() + timedelta(hours=7))
        r = self.client.delete(f"/api/appointments/{later}", headers=self.h(self.p1), json={"reason": "Sick"})
        self.assertEqual(r.status_code, 200)

    def test_cancellation_is_logged_and_slot_reopens(self):
        self.assertEqual(self.book(self.p1, self.doc1, "11:00").status_code, 201)
        appt = self.client.get("/api/appointments", headers=self.h(self.p1)).json["appointments"][0]
        self.assertTrue(appt["cancellable"])
        self.assertEqual(self.client.delete(f"/api/appointments/{appt['id']}", headers=self.h(self.p1),
                                            json={"reason": "Travelling"}).status_code, 200)
        logs = self.client.get("/api/admin/cancellations", headers=self.h(self.admin)).json["logs"]
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["reason"], "Travelling")
        self.assertEqual(logs[0]["cancelled_by_role"], "patient")
        # another patient can now book the freed slot
        self.assertEqual(self.book(self.p2, self.doc1, "11:00").status_code, 201)

    def test_cannot_cancel_someone_elses_appointment(self):
        self.book(self.p1, self.doc1, "09:00")
        appt = self.client.get("/api/appointments", headers=self.h(self.p1)).json["appointments"][0]
        r = self.client.delete(f"/api/appointments/{appt['id']}", headers=self.h(self.p2))
        self.assertEqual(r.status_code, 403)

    # --- visibility
    def test_patient_sees_only_available_doctor_sees_all(self):
        self.book(self.p1, self.doc1, "09:00")
        qs = f"start={self.day}&end={self.day}"
        pat = self.client.get(f"/api/slots?doctor_id={self.doc1['id']}&{qs}", headers=self.h(self.p2)).json["slots"]
        self.assertNotIn(slot(self.day, "09:00"), [s["datetime"] for s in pat])
        self.assertTrue(all(s["status"] == "available" for s in pat))
        self.assertTrue(all("patient_name" not in s for s in pat))
        doc = self.client.get(f"/api/slots?{qs}", headers=self.h(self.doc1)).json["slots"]
        by_dt = {s["datetime"]: s for s in doc}
        self.assertEqual(by_dt[slot(self.day, "09:00")]["status"], "booked")
        self.assertEqual(by_dt[slot(self.day, "09:00")]["patient_name"], "Demo Patient")
        self.assertEqual(by_dt[slot(self.day, "09:30")]["status"], "available")

    # --- roles
    def test_role_based_access(self):
        self.assertEqual(self.client.get("/api/admin/users", headers=self.h(self.p1)).status_code, 403)
        self.assertEqual(self.client.get("/api/admin/cancellations", headers=self.h(self.doc1)).status_code, 403)
        self.assertEqual(self.client.get("/api/admin/users").status_code, 401)
        self.assertEqual(self.client.post("/api/appointments", headers=self.h(self.doc1),
                                          json={"doctor_id": self.doc1["id"],
                                                "datetime": slot(self.day, "09:00")}).status_code, 403)
        self.assertEqual(self.client.get("/api/admin/users", headers=self.h(self.admin)).status_code, 200)

    def test_admin_creates_doctor_with_default_hours(self):
        r = self.client.post("/api/admin/doctors", headers=self.h(self.admin),
                             json={"name": "New Doc", "email": "new@clinic.com", "password": "Doctor@1",
                                   "specialty": "ENT"})
        self.assertEqual(r.status_code, 201)
        slots = self.client.get(f"/api/slots?doctor_id={r.json['id']}&start={self.day}&end={self.day}",
                                headers=self.h(self.p1)).json["slots"]
        self.assertGreater(len(slots), 0)

    def test_registration_validation(self):
        r = self.client.post("/api/auth/register", json={"name": "A", "email": "bad", "password": "secret1"})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/auth/register", json={"name": "A", "email": "patient@example.com", "password": "secret1"})
        self.assertEqual(r.status_code, 409)

    # --- reminders
    def test_reminder_sent_once_within_24h(self):
        soon = self.raw_insert(self.doc1, self.p1, datetime.now() + timedelta(hours=20))
        far = self.raw_insert(self.doc1, self.p1, datetime.now() + timedelta(days=3))
        conn = connect(self.app.config["DATABASE"])
        try:
            self.assertEqual(send_due_reminders(conn, self.app.config), 1)
            self.assertEqual(send_due_reminders(conn, self.app.config), 0)  # not sent twice
            flags = dict(conn.execute("SELECT id, reminder_sent FROM appointments").fetchall())
            self.assertEqual(flags[soon], 1)
            self.assertEqual(flags[far], 0)
            channels = [r[0] for r in conn.execute("SELECT channel FROM notifications")]
            self.assertEqual(sorted(channels), ["email", "sms"])
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
