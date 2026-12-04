from werkzeug.security import generate_password_hash



def default_availability():
    rules = []
    for weekday in range(5):  # Monday-Friday
        rules.append((weekday, "09:00", "13:00"))
        rules.append((weekday, "14:00", "17:00"))
    return rules


def add_user(db, name, email, password, role, phone=None, specialty=None):
    cur = db.execute(
        "INSERT INTO users (name, email, phone, password_hash, role, specialty) VALUES (?, ?, ?, ?, ?, ?)",
        (name, email.lower(), phone, generate_password_hash(password), role, specialty),
    )
    return cur.lastrowid


def set_default_availability(db, doctor_id):
    for weekday, start, end in default_availability():
        db.execute(
            "INSERT INTO availability (doctor_id, weekday, start_time, end_time) VALUES (?, ?, ?, ?)",
            (doctor_id, weekday, start, end),
        )


def seed_demo(db):
    """Create demo accounts the first time the app starts (empty users table)."""
    if db.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
        return
    add_user(db, "Clinic Admin", "admin@clinic.com", "Admin@123", "admin")
    for name, email, spec in [
        ("Asha Rao", "dr.rao@clinic.com", "General Medicine"),
        ("John Smith", "dr.smith@clinic.com", "Cardiology"),
    ]:
        doctor_id = add_user(db, name, email, "Doctor@123", "doctor", specialty=spec)
        set_default_availability(db, doctor_id)
    add_user(db, "Demo Patient", "patient@example.com", "Patient@123", "patient", phone="+919876543210")
