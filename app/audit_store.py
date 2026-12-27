"""Where the monthly source audit waits until Discord has it.

tools/source_audit.py saves its result as data/audits/pending.json; the
Discord bot fetches it (GET /api/audit), posts it in #monthly-audit and says
so (POST /api/audit/ack), and it is deleted. Nothing builds up: the only file
that stays is grades.json, last month's grades, overwritten each month, for
the "got worse / recovered" lines."""

import json
import os
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent / "data" / "audits"
PENDING = DIR / "pending.json"
GRADES = DIR / "grades.json"


def _write(path: Path, doc: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False))
    os.replace(tmp, path)


def last_grades() -> dict | None:
    try:
        return json.loads(GRADES.read_text())
    except (OSError, ValueError):
        return None


def save(date: str, summary: str, counts: dict, grades: dict) -> None:
    _write(PENDING, {"date": date, "summary": summary, "counts": counts})
    _write(GRADES, {"date": date, "grades": grades})


def pending() -> dict | None:
    try:
        return json.loads(PENDING.read_text())
    except (OSError, ValueError):
        return None


def posted(date: str) -> bool:
    got = pending()
    if got and got.get("date") == date:
        PENDING.unlink(missing_ok=True)
        return True
    return False
