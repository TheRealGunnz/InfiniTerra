import hashlib
import hmac
import json
import re
import secrets
from pathlib import Path

_DIR = Path(__file__).parent.parent / "data" / "cfgs"
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,32}$")
_MASK = "__it_keep__"
_MAX = 5000

_SECRET_PATHS = (
    ("debridServices", "apiKey"), ("usenetServices", "password"),
    ("newznabIndexers", "apiKey"), ("nntpProviders", "password"),
    ("usenetServices", "username"), ("addonSources", "apiKey"),
)

def _dir() -> Path:
    _DIR.mkdir(parents=True, exist_ok=True)
    return _DIR

def _path(cid: str) -> Path | None:
    if not _ID_RE.match(cid):
        return None
    return _dir() / f"{cid}.json"

def new_id() -> str:
    return secrets.token_urlsafe(9)

def save(cid: str, cfg: dict) -> bool:
    p = _path(cid)
    if p is None:
        return False
    if len(list(_dir().glob("*.json"))) >= _MAX and not p.exists():
        return False
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg))
    tmp.replace(p)
    return True

def load(cid: str) -> dict | None:
    p = _path(cid)
    if p is None or not p.exists():
        return None
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None

_EDIT = "_edit"

def new_edit_token() -> tuple[str, str]:
    token = secrets.token_urlsafe(24)
    return token, hashlib.sha256(token.encode()).hexdigest()

def edit_hash(cfg: dict | None) -> str | None:
    return (cfg or {}).get(_EDIT)

def edit_ok(cfg: dict | None, token: str | None) -> bool:
    stored = edit_hash(cfg)
    if not stored:
        return False
    given = hashlib.sha256((token or "").encode()).hexdigest()
    return hmac.compare_digest(stored, given)

def masked(cfg: dict) -> dict:
    cfg = json.loads(json.dumps(cfg))
    cfg.pop(_EDIT, None)
    for key, field in _SECRET_PATHS:
        for item in cfg.get(key) or []:
            if isinstance(item, dict) and item.get(field):
                item[field] = _MASK
    return cfg

def unmask(cfg: dict, stored: dict) -> dict:
    for key, field in _SECRET_PATHS:
        old = (stored or {}).get(key) or []
        for i, item in enumerate(cfg.get(key) or []):
            if isinstance(item, dict) and item.get(field) == _MASK:
                item[field] = (old[i] or {}).get(field) if i < len(old) else None
    return cfg
