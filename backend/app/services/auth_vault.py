from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import time

from app.core.config import Settings

logger = logging.getLogger(__name__)

AUTH_COOKIE_NAME = "nexora_session"
SESSION_TTL_SECONDS = 60 * 60 * 24 * 14  # 14 days
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1


def hash_password(password: str) -> str:
    """Standard salted scrypt password hash (stdlib, zero extra dependencies)."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=32,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n_s, r_s, p_s, salt_hex, expected_hex = stored.split("$", 5)
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(expected_hex)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=len(expected),
        )
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _signing_secret(settings: Settings) -> bytes | None:
    raw = (settings.nexora_key_secret or settings.nexora_auth_token or "").strip()
    if len(raw) >= 16:
        return raw.encode("utf-8")
    if not settings.is_vercel:
        # Local dev convenience fallback derived from stable app path (never used in cloud)
        return hashlib.sha256(f"nexora-local-dev:{settings.data_dir_path}".encode()).digest()
    return None


def sign_session_cookie(user_id: str, settings: Settings) -> str | None:
    secret = _signing_secret(settings)
    if not secret:
        return None
    exp = int(time.time()) + SESSION_TTL_SECONDS
    payload = f"{user_id}.{exp}".encode("ascii")
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()
    return f"{user_id}.{exp}.{sig}"


def verify_session_cookie(cookie_val: str | None, settings: Settings) -> str | None:
    if not cookie_val:
        return None
    secret = _signing_secret(settings)
    if not secret:
        return None
    parts = cookie_val.split(".")
    if len(parts) != 3:
        return None
    uid, exp_s, sig = parts
    try:
        if int(exp_s) < int(time.time()):
            return None
    except ValueError:
        return None
    expected = hmac.new(secret, f"{uid}.{exp_s}".encode("ascii"), hashlib.sha256).hexdigest()
    return uid if hmac.compare_digest(sig, expected) else None


def vault_available(settings: Settings) -> tuple[bool, str]:
    """Check whether real AEAD per-user API key encryption (Fernet) is available."""
    if len((settings.nexora_key_secret or "").strip()) < 16:
        return False, "Set NEXORA_KEY_SECRET (>= 16 chars) to enable encrypted per-user BYOK storage."
    try:
        import cryptography.fernet  # noqa: F401
        return True, "Encrypted BYOK vault active (Fernet AEAD)."
    except ImportError:
        return False, "Install the `cryptography` package to enable encrypted per-user BYOK key storage."


def _fernet(settings: Settings):  # type: ignore[no-untyped-def]
    from cryptography.fernet import Fernet

    raw = settings.nexora_key_secret.strip().encode("utf-8")
    key = base64.urlsafe_b64encode(hashlib.sha256(raw).digest())
    return Fernet(key)


def encrypt_user_secret(plaintext: str, settings: Settings) -> str:
    ok, reason = vault_available(settings)
    if not ok:
        raise RuntimeError(reason)
    return _fernet(settings).encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_user_secret(ciphertext: str, settings: Settings) -> str:
    ok, reason = vault_available(settings)
    if not ok:
        raise RuntimeError(reason)
    return _fernet(settings).decrypt(ciphertext.encode("ascii")).decode("utf-8")


def load_user_secrets_map(db, user_id: str | None, settings: Settings) -> dict[str, str]:  # type: ignore[no-untyped-def]
    """Decrypt all saved BYOK keys for a signed-in user into a request-local dict."""
    if not user_id:
        return {}
    ok, _reason = vault_available(settings)
    if not ok:
        return {}
    from app.models.entities import UserSecret

    rows = db.query(UserSecret).filter(UserSecret.user_id == user_id).all()
    out: dict[str, str] = {}
    for row in rows:
        try:
            val = decrypt_user_secret(row.ciphertext, settings).strip()
            if val:
                out[row.slot] = val
        except Exception as exc:
            logger.warning("Skipping undecryptable BYOK slot %s: %s", row.slot, type(exc).__name__)
            continue
    return out
