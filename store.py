"""JSON-file persistence under DATA_DIR: drafts, published lists, check-offs, miss log, sent log."""
import json
import os
import tempfile
import threading
from datetime import date as date_cls, datetime, timezone

_DEFAULT_SETTINGS = {"student_name": "", "pet_name": ""}
_write_lock = threading.RLock()


def data_dir():
    return os.getenv("DATA_DIR", os.path.dirname(os.path.abspath(__file__)))


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f, indent=2)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _read_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _dated(d, kind, date):
    # Only real ISO dates ever become file names (blocks "../" tricks via ?date=).
    if not isinstance(date, str) or date_cls.fromisoformat(date).isoformat() != date:
        raise ValueError(f"not an ISO date: {date!r}")
    return os.path.join(d, kind, f"{date}.json")


def load_draft(d, date):
    return _read_json(_dated(d, "drafts", date), None)


def save_draft(d, date, draft):
    _atomic_write_json(_dated(d, "drafts", date), draft)


def load_published(d, date):
    return _read_json(_dated(d, "published", date), None)


def publish(d, date, items, by):
    _atomic_write_json(_dated(d, "published", date),
                       {"items": items, "published_at": _now(), "by": by})


def load_checks(d, date):
    data = _read_json(_dated(d, "checks", date), [])
    return set(data) if isinstance(data, list) else set()


def set_check(d, date, item_id, done):
    with _write_lock:
        checks = load_checks(d, date)
        (checks.add if done else checks.discard)(item_id)
        _atomic_write_json(_dated(d, "checks", date), sorted(checks))


def log_miss(d, entry):
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "misses.jsonl"), "a") as f:
        f.write(json.dumps({**entry, "logged_at": _now()}) + "\n")


def load_sent(d, date):
    data = _read_json(_dated(d, "sent", date), [])
    return set(data) if isinstance(data, list) else set()


def mark_sent(d, date, key):
    with _write_lock:
        sent = load_sent(d, date)
        sent.add(key)
        _atomic_write_json(_dated(d, "sent", date), sorted(sent))


def load_settings(d):
    data = _read_json(os.path.join(d, "settings.json"), {})
    return {**_DEFAULT_SETTINGS, **(data if isinstance(data, dict) else {})}
