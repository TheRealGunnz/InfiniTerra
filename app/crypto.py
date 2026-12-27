import hashlib
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from .settings import get_settings


@lru_cache
def _fernet():
    """MultiFernet — .infiniterra-secret may hold multiple keys (one per line).
    Line 1 encrypts; all lines decrypt — rotate by prepending a new key."""
    keys = [k.strip() for k in get_settings().secret_key.splitlines() if k.strip()]
    if len(keys) == 1:
        return Fernet(keys[0].encode())
    from cryptography.fernet import MultiFernet
    return MultiFernet([Fernet(k.encode()) for k in keys])


def encrypt_config(config_json: str) -> str:
    """Encrypt a JSON config string into a URL-safe token."""
    return _fernet().encrypt(config_json.encode()).decode()


def decrypt_config(token: str) -> str | None:
    """Decrypt a URL token back to JSON; None if invalid/forged.
    Enforces INFINITERRA_CONFIG_TTL seconds when set."""
    try:
        ttl = get_settings().config_ttl or None
        return _fernet().decrypt(token.encode(), ttl=ttl).decode()
    except (InvalidToken, ValueError):
        return None


def cache_key(*parts: str) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()


def sig(*parts: str) -> str:
    """HMAC token signature — protects playback/nzb URLs from tampering."""
    import hmac
    from .settings import get_settings
    key = get_settings().secret_key.splitlines()[0].strip()
    return hmac.new(key.encode(),
                    "|".join(str(p) for p in parts).encode(),
                    hashlib.sha256).hexdigest()[:24]


def sig_ok(expected: str, *parts: str) -> bool:
    import hmac
    return hmac.compare_digest(expected, sig(*parts))
