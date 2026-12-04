import os
import sqlite3

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    email         TEXT NOT NULL UNIQUE,
    phone         TEXT,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('doctor', 'patient', 'admin')),
    specialty     TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS availability (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    doctor_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    weekday    INTEGER NOT NULL CHECK (weekday BETWEEN 0 AND 6),
    start_time TEXT NOT NULL,
    end_time   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS appointments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    doctor_id     INTEGER NOT NULL REFERENCES users(id),
    patient_id    INTEGER NOT NULL REFERENCES users(id),
    datetime      TEXT NOT NULL,
    duration_min  INTEGER NOT NULL,
    reminder_sent INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (doctor_id, datetime)
);
CREATE INDEX IF NOT EXISTS idx_appt_patient ON appointments (patient_id, datetime);

CREATE TABLE IF NOT EXISTS cancellation_logs (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    appointment_id       INTEGER NOT NULL,
    doctor_id            INTEGER NOT NULL,
    doctor_name          TEXT NOT NULL,
    patient_id           INTEGER NOT NULL,
    patient_name         TEXT NOT NULL,
    appointment_datetime TEXT NOT NULL,
    cancelled_by_id      INTEGER NOT NULL,
    cancelled_by_name    TEXT NOT NULL,
    cancelled_by_role    TEXT NOT NULL,
    cancelled_at         TEXT NOT NULL,
    hours_before         REAL NOT NULL,
    reason               TEXT
);

CREATE TABLE IF NOT EXISTS notifications (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL,
    appointment_id INTEGER,
    channel        TEXT NOT NULL,
    recipient      TEXT NOT NULL,
    message        TEXT NOT NULL,
    status         TEXT NOT NULL,
    created_at     TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
"""


def connect(path):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    # isolation_level=None -> autocommit; transactions are opened explicitly
    conn = sqlite3.connect(path, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(app):
    conn = connect(app.config["DATABASE"])
    try:
        conn.executescript(SCHEMA)
    finally:
        conn.close()
    app.teardown_appcontext(close_db)
