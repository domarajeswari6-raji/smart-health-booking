"""Application configuration. Values can be overridden with environment variables or a .env file."""
import os

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def load_dotenv(path=None):
    """Tiny .env loader (avoids an extra dependency)."""
    path = path or os.path.join(BASE_DIR, ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_dotenv()


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-change-me")
    DATABASE = os.environ.get("DATABASE", os.path.join(BASE_DIR, "data", "clinic.db"))
    TOKEN_MAX_AGE = 60 * 60 * 12  # login token lifetime (seconds)

    # Business rules
    SLOT_MINUTES = 30
    CANCEL_MIN_HOURS = 6          # cancel at least 6h before the appointment
    MAX_WEEKLY_PER_DOCTOR = 2     # max 2 appointments / patient / doctor / week
    REMINDER_HOURS = 24           # reminder is sent 24h before
    REMINDER_INTERVAL_SECONDS = 60

    # Notifications (optional)
    SMTP_HOST = os.environ.get("SMTP_HOST", "")
    SMTP_PORT = int(os.environ.get("SMTP_PORT", "587") or 587)
    SMTP_USER = os.environ.get("SMTP_USER", "")
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
    SMTP_FROM = os.environ.get("SMTP_FROM", "clinic@example.com")
    TWILIO_ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID", "")
    TWILIO_AUTH_TOKEN = os.environ.get("TWILIO_AUTH_TOKEN", "")
    TWILIO_FROM_NUMBER = os.environ.get("TWILIO_FROM_NUMBER", "")

    SEED_DEMO = True
    START_SCHEDULER = True
