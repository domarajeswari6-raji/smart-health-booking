from functools import wraps

from flask import current_app, g, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from .db import get_db
from .errors import ApiError


def _serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="auth-token")


def make_token(user_id):
    return _serializer().dumps({"uid": user_id})


def _user_from_request():
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    try:
        data = _serializer().loads(header[7:], max_age=current_app.config["TOKEN_MAX_AGE"])
    except (BadSignature, SignatureExpired):
        return None
    row = get_db().execute(
        "SELECT id, name, email, phone, role, specialty FROM users WHERE id = ?",
        (data.get("uid"),),
    ).fetchone()
    return dict(row) if row else None


def require_auth(*roles):
    """Role based access control. Usage: @require_auth('admin') or @require_auth()."""

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = _user_from_request()
            if user is None:
                raise ApiError(401, "Please log in.")
            if roles and user["role"] not in roles:
                raise ApiError(403, "You do not have permission to do that.")
            g.user = user
            return fn(*args, **kwargs)

        return wrapper

    return decorator
