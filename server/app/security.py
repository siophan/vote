import base64
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

import jwt

from app.config import get_settings

ALGORITHM = "HS256"
ADMIN_TOKEN_TYPE = "admin"


# ---------- mini-program user tokens ----------


def create_token(user_id: int) -> str:
    s = get_settings()
    now = datetime.now(UTC)
    payload = {"sub": str(user_id), "iat": now, "exp": now + timedelta(days=s.JWT_EXPIRE_DAYS)}
    return jwt.encode(payload, s.JWT_SECRET, algorithm=ALGORITHM)


def decode_token(token: str) -> int | None:
    try:
        payload = jwt.decode(token, get_settings().JWT_SECRET, algorithms=[ALGORITHM])
        if "typ" in payload:  # admin console tokens are not user tokens
            return None
        return int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        return None


def signup_ticket(user_id: int) -> str:
    """Allow only the creating login to finish an invitation received in flight."""
    return jwt.encode({"typ": "signup-invite", "sub": str(user_id),
                       "exp": datetime.now(UTC) + timedelta(minutes=5)},
                      get_settings().JWT_SECRET, algorithm=ALGORITHM)


def valid_signup_ticket(ticket: str, user_id: int) -> bool:
    try:
        claims = jwt.decode(ticket, get_settings().JWT_SECRET, algorithms=[ALGORITHM],
                            options={"require": ["exp", "sub", "typ"]})
        return claims["typ"] == "signup-invite" and claims["sub"] == str(user_id)
    except jwt.PyJWTError:
        return False


# ---------- admin console tokens ----------


def create_admin_token(account_id: int, token_version: int) -> str:
    s = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(account_id),
        "typ": ADMIN_TOKEN_TYPE,
        "ver": token_version,
        "iat": now,
        "exp": now + timedelta(hours=s.ADMIN_TOKEN_EXPIRE_HOURS),
    }
    return jwt.encode(payload, s.JWT_SECRET, algorithm=ALGORITHM)


def decode_admin_token(token: str) -> tuple[int, int] | None:
    """Return (account_id, token_version), or None when invalid/expired/not an admin token."""
    try:
        payload = jwt.decode(token, get_settings().JWT_SECRET, algorithms=[ALGORITHM])
        if payload.get("typ") != ADMIN_TOKEN_TYPE:
            return None
        return int(payload["sub"]), int(payload["ver"])
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        return None


# ---------- passwords (stdlib scrypt) ----------

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P, _SCRYPT_LEN = 2**14, 8, 1, 32


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_SCRYPT_LEN)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, digest = stored.split("$")
        if algo != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(
            password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=len(expected)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


# Verified against when the username does not exist, so a miss costs the same time as a wrong password.
DUMMY_PASSWORD_HASH = hash_password(secrets.token_hex(16))
