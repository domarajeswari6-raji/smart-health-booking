"""Email / SMS senders. Without credentials they run in 'simulated' mode (console + DB log)."""
import base64
import smtplib
import urllib.parse
import urllib.request
from email.message import EmailMessage


def send_email(cfg, to_addr, subject, body):
    if not cfg.get("SMTP_HOST"):
        print(f"[SIMULATED EMAIL] to={to_addr} subject={subject!r}\n  {body}")
        return "simulated"
    msg = EmailMessage()
    msg["From"] = cfg["SMTP_FROM"]
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP(cfg["SMTP_HOST"], cfg["SMTP_PORT"], timeout=20) as smtp:
        smtp.starttls()
        if cfg.get("SMTP_USER"):
            smtp.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
        smtp.send_message(msg)
    return "sent"


def send_sms(cfg, to_number, body):
    sid, token, sender = cfg.get("TWILIO_ACCOUNT_SID"), cfg.get("TWILIO_AUTH_TOKEN"), cfg.get("TWILIO_FROM_NUMBER")
    if not (sid and token and sender):
        print(f"[SIMULATED SMS] to={to_number}\n  {body}")
        return "simulated"
    url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
    data = urllib.parse.urlencode({"To": to_number, "From": sender, "Body": body}).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    auth = base64.b64encode(f"{sid}:{token}".encode()).decode()
    req.add_header("Authorization", f"Basic {auth}")
    with urllib.request.urlopen(req, timeout=20) as resp:
        if resp.status >= 300:
            raise RuntimeError(f"Twilio returned HTTP {resp.status}")
    return "sent"
