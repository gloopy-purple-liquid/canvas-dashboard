"""Once a minute: decide which Home Assistant notifications are due and send them once."""
import logging
import os
import threading
import time
from datetime import datetime

import store
from day_items import local_now, normalize_time
from notify import ha_notify
from review import get_or_build_draft

log = logging.getLogger(__name__)


def _hhmm(name, default):
    h, m = map(int, os.getenv(name, default).split(":"))
    return h * 60 + m


def _services(name):
    return [s.strip() for s in os.getenv(name, "").split(",") if s.strip()]


def parse_class_time(time_str, on_date):
    try:
        t = datetime.strptime(normalize_time(time_str) or "", "%I:%M %p")
    except ValueError:
        return None
    return on_date.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)


def due_notifications(now, data_dir):
    if now.weekday() >= 5:
        return []
    date = now.date().isoformat()
    sent = store.load_sent(data_dir, date)
    minutes = now.hour * 60 + now.minute
    public = os.getenv("PUBLIC_URL", "").rstrip("/")
    published = store.load_published(data_dir, date)
    due = []

    if minutes >= _hhmm("DRAFT_TIME", "06:30") and published is None:
        draft = get_or_build_draft(date, fresh=True)
        if draft["items"] or draft.get("error"):
            for svc in _services("HA_PARENT_NOTIFY"):
                if draft.get("error"):
                    due.append((f"draft_error:{svc}", svc, "Today's list",
                                "Couldn't read Canvas. Open the check screen to add today's items by hand.",
                                f"{public}/review"))
                else:
                    n = len(draft.get("catch_up") or [])
                    extra = f" ({n} catch-up{'s' if n != 1 else ''} for you)" if n else ""
                    due.append((f"draft_ready:{svc}", svc, "Today's list",
                                f"Today's list is ready to check{extra}", f"{public}/review"))
                if minutes >= _hhmm("CHECK_DEADLINE", "08:30"):
                    due.append((f"deadline:{svc}", svc, "Today's list",
                                "Not sent yet. Student sees 'list on its way'.", f"{public}/review"))

    student = os.getenv("HA_STUDENT_NOTIFY", "").strip()
    if student and published:
        lead = int(os.getenv("CLASS_LEAD_MIN", "5"))
        for item in published["items"]:
            if item.get("kind") != "class":
                continue
            start = parse_class_time(item.get("time"), now)
            if start is None:
                continue
            ahead = int((start - now).total_seconds() // 60)
            if 0 <= ahead <= lead and (start - now).total_seconds() > 0:
                due.append((f"class:{item['id']}", student, "Class soon",
                            f"{item.get('course_name') or item.get('label')} in {ahead} min. "
                            "Time to head to your Chromebook.",
                            item.get("zoom_url") or f"{public}/"))
    return [d for d in due if d[0] not in sent]


def tick(now, data_dir):
    date = now.date().isoformat()
    for key, service, title, message, url in due_notifications(now, data_dir):
        if ha_notify(service, title, message, url):
            store.mark_sent(data_dir, date, key)


def run_forever():
    while True:
        try:
            tick(local_now(), store.data_dir())
        except Exception as exc:
            log.warning("scheduler tick failed: %s", exc)
        time.sleep(60)


def start():
    threading.Thread(target=run_forever, name="ha-scheduler", daemon=True).start()
