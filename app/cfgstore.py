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
    ("usenetServices", "apiKey"),
)

# single settings that are keys
_TOP_SECRETS = ("torrentclawApiKey", "orionApiKey",
                "febboxClientId", "febboxClientSecret",
                "febboxCookie")

# what makes a list entry "the same one" when rows were moved or removed
_IDENTITY = {
    "debridServices": ("service", "storeName"), "usenetServices": ("service",),
    "newznabIndexers": ("name", "url"), "nntpProviders": ("name", "host"),
    "addonSources": ("name", "url"),
}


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
    """(token for the owner's edit link, hash kept with the config)."""
    token = secrets.token_urlsafe(24)
    return token, hashlib.sha256(token.encode()).hexdigest()


def edit_hash(cfg: dict | None) -> str | None:
    return (cfg or {}).get(_EDIT)


def edit_ok(cfg: dict | None, token: str | None) -> bool:
    """True when the token matches. Configs saved before edit tokens existed
    have none: they may be loaded masked and saved once, which gives them one."""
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
    if (cfg.get("filtering") or {}).get("tmdbApiKey"):
        cfg["filtering"]["tmdbApiKey"] = _MASK
    for key in _TOP_SECRETS:
        if cfg.get(key):
            cfg[key] = _MASK
    if (cfg.get("indexerManager") or {}).get("apiKey"):
        cfg["indexerManager"]["apiKey"] = _MASK
    # addon URLs often carry the addon's own config, debrid keys included
    for item in cfg.get("addonSources") or []:
        if isinstance(item, dict) and item.get("url"):
            item["url"] = _MASK
    return cfg


def unmask(cfg: dict, stored: dict) -> dict:
    stored = stored or {}
    # hidden addon URLs first: they are part of what identifies an addon row
    old_addons = [a for a in stored.get("addonSources") or [] if isinstance(a, dict)]
    for i, item in enumerate(cfg.get("addonSources") or []):
        if isinstance(item, dict) and item.get("url") == _MASK:
            same = [a for a in old_addons if a.get("name") == item.get("name")]
            real = same[0] if same else (old_addons[i] if i < len(old_addons) else {})
            item["url"] = real.get("url") or ""
            if real in old_addons:
                old_addons.remove(real)
    for key in _TOP_SECRETS:
        if cfg.get(key) == _MASK:
            cfg[key] = stored.get(key)
    im = cfg.get("indexerManager")
    if isinstance(im, dict) and im.get("apiKey") == _MASK:
        im["apiKey"] = (stored.get("indexerManager") or {}).get("apiKey") or ""
    origin = {key: _match(key, cfg.get(key) or [], (stored or {}).get(key) or [])
              for key in _IDENTITY}
    for key, field in _SECRET_PATHS:
        for item, old in zip(cfg.get(key) or [], origin[key]):
            if isinstance(item, dict) and item.get(field) == _MASK:
                item[field] = old.get(field) or ""
    if (cfg.get("filtering") or {}).get("tmdbApiKey") == _MASK:
        cfg["filtering"]["tmdbApiKey"] = (
            (stored or {}).get("filtering") or {}).get("tmdbApiKey")
    return cfg


def _match(key: str, new: list, old: list) -> list[dict]:
    """The stored entry each new entry came from ({} when there is none), so a
    masked key goes back to its own service after rows were moved or removed.
    An entry that was edited in place is matched by its position."""
    def ident(item):
        return tuple((item or {}).get(f) or None for f in _IDENTITY[key])
    free = list(range(len(old)))
    out: list = [None] * len(new)
    for same_place in (True, False):
        for i, item in enumerate(new):
            if out[i] is not None:
                continue
            for j in free:
                if ident(old[j]) == ident(item) and (i == j or not same_place):
                    out[i] = old[j]
                    free.remove(j)
                    break
    for i in range(len(new)):
        if out[i] is None and i in free and key not in (
                "debridServices", "usenetServices"):
            out[i] = old[i]
    return [o or {} for o in out]
