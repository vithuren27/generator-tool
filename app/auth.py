"""Passwords, sessions, CSRF tokens and safe redirects."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets

from fastapi import Request

# scrypt parameters (stdlib, no extra dependency). N=2**14 uses ~16 MiB.
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

MIN_PASSWORD_LENGTH = 8


class LoginRequired(Exception):
    """Raised by routes that need a signed-in user; handled with a redirect."""

    def __init__(self, next_url: str = "/"):
        self.next_url = next_url


class CSRFError(Exception):
    pass


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return "scrypt${}${}${}${}${}".format(
        _SCRYPT_N,
        _SCRYPT_R,
        _SCRYPT_P,
        base64.b64encode(salt).decode(),
        base64.b64encode(digest).decode(),
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, digest_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        actual = hashlib.scrypt(
            password.encode(), salt=salt, n=int(n), r=int(r), p=int(p), dklen=len(expected)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def normalize_email(email: str) -> str:
    return email.strip().lower()


def validate_signup(email: str, password: str) -> dict[str, str]:
    errors: dict[str, str] = {}
    if not _EMAIL_RE.match(email) or len(email) > 320:
        errors["email"] = "Enter a valid email address."
    if len(password) < MIN_PASSWORD_LENGTH:
        errors["password"] = f"Use at least {MIN_PASSWORD_LENGTH} characters."
    elif len(password) > 256:
        errors["password"] = "That password is too long."
    return errors


# --- sessions -------------------------------------------------------------


def login_session(request: Request, user_id: int) -> None:
    # Rotate the session on login so a pre-login session can't be fixated.
    request.session.clear()
    request.session["uid"] = user_id
    request.session["csrf"] = secrets.token_urlsafe(32)


def logout_session(request: Request) -> None:
    request.session.clear()


def session_user_id(request: Request) -> int | None:
    uid = request.session.get("uid")
    return uid if isinstance(uid, int) else None


# --- CSRF -----------------------------------------------------------------


def csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return token


def check_csrf(request: Request, submitted: str | None) -> None:
    expected = request.session.get("csrf")
    if not expected or not submitted or not hmac.compare_digest(str(expected), str(submitted)):
        raise CSRFError()


# --- redirects ------------------------------------------------------------


def safe_next(url: str | None, default: str = "/") -> str:
    """Only allow same-site relative paths as post-login/checkout redirects."""
    if not url or not url.startswith("/") or url.startswith("//") or "\\" in url:
        return default
    return url
