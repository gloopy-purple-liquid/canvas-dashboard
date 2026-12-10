"""Flatten a built day (schedule + homepage tasks + assignments) into one list of items."""
import hashlib
import re
from datetime import datetime

_ASSIGNMENT_LINK = re.compile(r"/courses/\d+/assignments/(\d+)")


def _time_sort_key(time_str):
    try:
        t = datetime.strptime(time_str, "%I:%M %p")
        return t.hour * 60 + t.minute
    except (ValueError, TypeError):
        return float("inf")


def _short_course_name(name):
    # Course names carry a section/term code before a "(A-E)" grade-band marker,
    # e.g. "Humanities 6 Q1-Q1-1(A-E) 5-6(B,D)-Smith". Strip everything from the
    # code onward. The code is sometimes space-separated ("6 Q1-Q1-1"), sometimes
    # glued to the name with a hyphen ("Study Hall-26-27-1", "ADVISORY-Q1-1").
    name = (name or "").strip()
    marker = re.search(r"\([A-Za-z]-[A-Za-z]\)", name)
    if not marker:
        return name
    head = name[: marker.start()].rstrip()
    sp = head.rfind(" ")
    token = head[sp + 1:]
    if re.match(r"(Q\d|S\d|A-|A\d|\d)", token):
        cut = sp + 1  # the whole trailing token is the code
    else:
        hyphen = re.search(r"-(?=\d|Q\d|S\d)", token)  # code glued via hyphen
        cut = (sp + 1 + hyphen.start()) if hyphen else len(head)
    return head[:cut].strip() or name


def _item(**kw):
    base = {"id": "", "kind": "task", "course_id": None, "course_name": "", "label": "",
            "time": None, "zoom_url": None, "url": None, "optional": False,
            "submittable": False, "content_id": None, "done_canvas": False, "source": "canvas"}
    base.update(kw)
    return base


def day_to_items(day):
    classes = []
    for e in day.get("schedule", []):
        key = e.get("course_id") or e.get("manual_id") or ""
        classes.append(_item(
            id=f"class:{key}:{e.get('time', '')}", kind="class",
            course_id=e.get("course_id"), course_name=_short_course_name(e.get("course_name", "")),
            label=e.get("title", ""), time=e.get("time") or None, zoom_url=e.get("zoom_url"),
        ))
    classes.sort(key=lambda i: _time_sort_key(i["time"]))

    tasks = []
    for block in day.get("tasks", []):
        cid = block.get("course_id")
        cname = _short_course_name(block.get("course_name", ""))
        for it in block.get("items", []):
            suffix = it.get("content_id") or hashlib.sha1(it.get("title", "").encode()).hexdigest()[:10]
            content_id, submittable = it.get("content_id"), bool(it.get("submittable"))
            linked = _ASSIGNMENT_LINK.search(it.get("url") or "")
            if not content_id and linked:  # homepage item that links straight to an assignment
                content_id, submittable = linked.group(1), True
            tasks.append(_item(
                id=f"task:{cid}:{suffix}", course_id=cid, course_name=cname,
                label=it.get("title", ""), url=it.get("url"), optional=bool(it.get("optional")),
                submittable=submittable, content_id=content_id,
                done_canvas=bool(it.get("submitted")),
            ))

    for a in day.get("assignments", []):
        tasks.append(_item(
            id=f"asg:{a['id']}", course_id=a.get("course_id"),
            course_name=_short_course_name(a.get("course_name", "")), label=a.get("title", ""),
            submittable=True, content_id=a.get("id"),
        ))
    return classes + tasks


def _local_tz():
    import os
    from zoneinfo import ZoneInfo
    return ZoneInfo(os.getenv("TZ_NAME", "America/Los_Angeles"))


def local_now():
    return datetime.now(_local_tz())


def local_today():
    return local_now().date().isoformat()


def local_tzoffset(date_str):
    """Minutes, UTC minus local (JS getTimezoneOffset convention; positive in the US)."""
    from datetime import date
    d = date.fromisoformat(date_str)
    off = datetime(d.year, d.month, d.day, 12, tzinfo=_local_tz()).utcoffset()
    return int(-off.total_seconds() // 60)


def is_iso_date(value):
    from datetime import date
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


_TIME_RE = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m?\.?\s*$|^\s*(\d{1,2}):(\d{2})\s*$", re.I)


def normalize_time(value):
    """'9am', '2:30pm', '14:00', '10:00 AM' -> '9:00 AM' style; anything else -> stripped text or None."""
    if value is None:
        return None
    text = str(value).strip()
    m = _TIME_RE.match(text)
    if not m:
        return text or None
    if m.group(3):
        h, mins, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3).upper() + "M"
        if not (1 <= h <= 12):
            return text
    else:
        h24, mins = int(m.group(4)), int(m.group(5))
        if h24 > 23:
            return text
        ampm = "AM" if h24 < 12 else "PM"
        h = h24 % 12 or 12
    if mins > 59:
        return text
    return f"{h}:{mins:02d} {ampm}"


def sort_items(items):
    """Classes first, ordered by time (unparseable last); tasks keep their order."""
    classes = sorted((i for i in items if i.get("kind") == "class"), key=lambda i: _time_sort_key(i.get("time")))
    return classes + [i for i in items if i.get("kind") != "class"]
