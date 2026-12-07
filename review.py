"""Parent review: build a draft day from Canvas, let a parent fix it, publish it."""
import functools
import os
import re
import threading
import uuid
from datetime import datetime, timezone

from datetime import date as date_cls

from flask import Blueprint, abort, jsonify, redirect, render_template, request, session

import store
from day_items import (_local_tz, _short_course_name, day_to_items, is_iso_date, local_today, local_tzoffset,
                       normalize_time, sort_items)

review_bp = Blueprint("review", __name__)
_lock = threading.Lock()


def _app():
    import app as app_module  # late import: app imports this module
    return app_module


def _is_parent():
    return bool(session.get("parent")) or not os.getenv("REVIEW_PIN")


def parent_required(view):
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        if _is_parent():
            return view(*args, **kwargs)
        if request.path.startswith("/api/"):
            return jsonify({"error": "parent login required"}), 401
        return redirect("/review/login")
    return wrapper


def _missing_ids():
    try:
        return {str(a.get("id")) for a in _app().canvas_client.get_missing_assignments()}
    except Exception:
        return set()


_WEEK_DATE_PREFIX = re.compile(r"^\s*(w\d+\w*)?[\s:_-]*(\d{1,2}/\d{1,2})?")
_ACTION_LABEL = re.compile(r"^\s*(submit|complete|turn in|do)\s*:\s*")


def _title_key(course_id, title):
    """'W13:12/4 Exit Ticket', 'SUBMIT : Exit Ticket' and 'EXIT TICKET' in the same course compare equal."""
    rest = _ACTION_LABEL.sub("", (title or "").lower(), count=1)
    rest = _WEEK_DATE_PREFIX.sub("", rest, count=1)
    return str(course_id), re.sub(r"[^a-z0-9]+", "", rest)


MIN_PREFIX_KEY = 12


def _duplicates_assignment(key, asg_keys):
    """Exact title match, or one title extends the other ("... follow-up - don't forget!")."""
    if key in asg_keys:
        return True
    cid, title = key
    for acid, atitle in asg_keys:
        short, long_ = sorted((title, atitle), key=len)
        if acid == cid and len(short) >= MIN_PREFIX_KEY and long_.startswith(short):
            return True
    return False


def _trim_day(day):
    """Keep past-due assignments only if Canvas still lists them as missing (submitted ones drop off);
    drop homepage "continue" items and homepage items that duplicate an assignment by title."""
    start = day.get("today_start_utc") or ""
    missing = None
    kept, catch_up = [], []
    for a in day.get("assignments", []):
        if start and a.get("due_at") and a["due_at"] < start:
            if missing is None:
                missing = _missing_ids()
            if str(a["id"]) in missing:  # parents-only: never on the student's list
                catch_up.append({"id": str(a["id"]), "course_id": str(a.get("course_id") or ""),
                                 "course_name": _short_course_name(a.get("course_name", "")),
                                 "label": a.get("title", ""), "due_at": a["due_at"]})
            continue
        kept.append(a)
    # "continue" homepage items are multi-day work; the assignment shows up on its due day instead.
    asg_keys = {_title_key(a.get("course_id"), a.get("title")) for a in day.get("assignments", [])}
    tasks = [{**b, "items": [t for t in b.get("items", []) if t.get("type_label") != "continue"
                             and not _duplicates_assignment(_title_key(b.get("course_id"), t.get("title")), asg_keys)]}
             for b in day.get("tasks", [])]
    return {**day, "assignments": kept, "tasks": tasks, "catch_up": catch_up}


def _drop_ignored_titles(items):
    """ignore.json "title_patterns": case-insensitive substrings for recurring items to skip;
    "class_course_ids": courses whose live class is skipped (their work still shows)."""
    ignore = _app()._load_ignore()
    patterns = [p.lower() for p in ignore.get("title_patterns", []) if p.strip()]
    no_class = {str(c) for c in ignore.get("class_course_ids", [])}
    return [i for i in items
            if not any(p in (i.get("label") or "").lower() for p in patterns)
            and not (i.get("kind") == "class" and str(i.get("course_id")) in no_class)]


def _build_draft(date):
    try:
        day = _trim_day(_app().build_day(date, local_tzoffset(date)))
        return {"items": _drop_ignored_titles(day_to_items(day)), "error": None, "built_at": _now(),
                "catch_up": _drop_ignored_titles(day.get("catch_up", []))}
    except Exception as exc:
        return {"items": [], "error": str(exc), "built_at": _now(), "catch_up": []}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


ERROR_RETRY_SECONDS = 600


def _merge_manual(fresh, old):
    """Keep parent-added items (incl. catch-ups moved to the list) and parent notes across a rebuild."""
    old_items = (old or {}).get("items", [])
    notes = {i["id"]: i["note"] for i in old_items if i.get("note")}
    for i in fresh["items"]:
        if i["id"] in notes:
            i["note"] = notes[i["id"]]
    manual = [i for i in old_items if i.get("source") == "manual"]
    fresh["items"] = sort_items(fresh["items"] + manual)
    added = {i.get("catch_up", {}).get("id") for i in manual if i.get("catch_up")}
    fresh["catch_up"] = [c for c in fresh.get("catch_up", []) if c["id"] not in added]
    return fresh


def _stale_error(draft):
    if not draft.get("error"):
        return False
    try:
        built = datetime.fromisoformat(draft.get("built_at") or "")
    except ValueError:
        return True
    return (datetime.now(timezone.utc) - built).total_seconds() > ERROR_RETRY_SECONDS


def _built_before(draft, date):
    try:
        built = datetime.fromisoformat(draft.get("built_at") or "")
    except ValueError:
        return True
    return built.astimezone(_local_tz()).date().isoformat() < date


def get_or_build_draft(date, fresh=False):
    """fresh=True (the morning alert): rebuild a draft saved on an earlier day, keeping manual items."""
    with _lock:
        draft = store.load_draft(store.data_dir(), date)
        if draft is None or _stale_error(draft) or (fresh and _built_before(draft, date)):
            draft = _merge_manual(_build_draft(date), draft)
            store.save_draft(store.data_dir(), date, draft)
        return draft


def _courses():
    try:
        return [{"id": str(c["id"]), "name": _short_course_name(c["name"])}
                for c in _app().canvas_client.get_active_courses() if c.get("name")]
    except Exception:
        return []


def _date_arg(body=None):
    value = (body or {}).get("date") or request.args.get("date") or local_today()
    if not is_iso_date(value):
        abort(400, description="date must be YYYY-MM-DD")
    return value


@review_bp.route("/review/login", methods=["GET"])
def login_page():
    return render_template("review_login.html")


@review_bp.route("/review")
@parent_required
def review_page():
    return render_template("review.html", today=local_today(),
                           canvas_base_url=os.getenv("CANVAS_BASE_URL", "").rstrip("/"))


@review_bp.route("/print")
@parent_required
def print_page():
    date = _date_arg()
    published = store.load_published(store.data_dir(), date)
    items = published["items"] if published else get_or_build_draft(date)["items"]
    classes = [i for i in items if i.get("kind") == "class"]
    groups = {}
    for i in items:
        if i.get("kind") == "task":
            groups.setdefault(i.get("course_name") or "", []).append(i)
    label = date_cls.fromisoformat(date).strftime("%A, %B %-d")
    return render_template("print.html", date=date, date_label=label, is_draft=published is None,
                           classes=classes, task_groups=list(groups.items()),
                           settings=store.load_settings(store.data_dir()))


@review_bp.route("/review/login", methods=["POST"])
def login():
    pin = os.getenv("REVIEW_PIN")
    if pin and request.form.get("pin", "") == pin:
        session["parent"] = True
        session.permanent = True
        return redirect("/review")
    return "Wrong PIN", 401


@review_bp.route("/api/review")
@parent_required
def api_review():
    date = _date_arg()
    draft = get_or_build_draft(date)
    return jsonify({"date": date, "draft": draft,
                    "published": store.load_published(store.data_dir(), date),
                    "courses": _courses()})


@review_bp.route("/api/review/items", methods=["POST"])
@parent_required
def api_add_item():
    body = request.get_json() or {}
    date, kind = _date_arg(body), body.get("kind")
    label = (body.get("label") or "").strip()
    if kind not in ("class", "task") or not label:
        return jsonify({"error": "kind (class|task) and label are required"}), 400
    cid = str(body["course_id"]) if body.get("course_id") else None
    client = _app().canvas_client
    course_name = next((c["name"] for c in _courses() if c["id"] == cid), "")
    zoom = None
    if kind == "class" and cid:
        try:
            zoom = client.get_zoom_url(cid)
        except Exception:
            zoom = None
    item = {"id": "manual:" + uuid.uuid4().hex[:8], "kind": kind, "course_id": cid,
            "course_name": course_name, "label": label, "time": normalize_time(body.get("time")) if kind == "class" else None,
            "zoom_url": zoom, "url": None, "optional": False, "submittable": False,
            "content_id": None, "done_canvas": False, "source": "manual"}
    if (body.get("note") or "").strip():
        item["note"] = body["note"].strip()
    get_or_build_draft(date)
    with _lock:
        draft = store.load_draft(store.data_dir(), date)
        draft["items"] = sort_items(draft["items"] + [item])
        store.save_draft(store.data_dir(), date, draft)
    homepage = None
    if cid:
        try:
            homepage = client.get_front_page(cid)
        except Exception:
            homepage = None
    store.log_miss(store.data_dir(), {
        "type": "missing", "date": date, "kind": kind, "course_id": cid, "course_name": course_name,
        "label": label, "time": item["time"],
        "homepage_title": (homepage or {}).get("title"), "homepage_body": (homepage or {}).get("body")})
    return jsonify(item), 201


@review_bp.route("/api/review/items/<path:item_id>", methods=["PATCH"])
@parent_required
def api_edit_item(item_id):
    body = request.get_json() or {}
    date = _date_arg(body)
    with _lock:
        draft = store.load_draft(store.data_dir(), date) or {"items": []}
        item = next((i for i in draft["items"] if i["id"] == item_id), None)
        if item is None:
            return jsonify({"error": "not found"}), 404
        if "label" in body:
            item["label"] = str(body["label"]).strip() or item["label"]
        if "time" in body:
            item["time"] = normalize_time(body["time"])
        if "course_id" in body:
            item["course_id"] = str(body["course_id"]) if body["course_id"] else None
        if "note" in body:
            item["note"] = str(body["note"] or "").strip()
        draft["items"] = sort_items(draft["items"])
        store.save_draft(store.data_dir(), date, draft)
    return jsonify(item)


@review_bp.route("/api/review/items/<path:item_id>", methods=["DELETE"])
@parent_required
def api_delete_item(item_id):
    date = _date_arg()
    with _lock:
        draft = store.load_draft(store.data_dir(), date) or {"items": []}
        item = next((i for i in draft["items"] if i["id"] == item_id), None)
        if item is None:
            return jsonify({"error": "not found"}), 404
        draft["items"].remove(item)
        if item.get("catch_up"):  # back to the parents-only list
            draft["catch_up"] = draft.get("catch_up", []) + [item["catch_up"]]
        store.save_draft(store.data_dir(), date, draft)
    if item.get("source") == "canvas":
        store.log_miss(store.data_dir(), {"type": "extra", **item, "date": date})
    return jsonify({"ok": True})


@review_bp.route("/api/review/catch-up", methods=["POST"])
@parent_required
def api_add_catch_up():
    """Move a parents-only catch-up onto the student's list (kept across rebuilds like a manual item)."""
    body = request.get_json() or {}
    date = _date_arg(body)
    get_or_build_draft(date)
    with _lock:
        draft = store.load_draft(store.data_dir(), date)
        cu = next((c for c in draft.get("catch_up", []) if c["id"] == str(body.get("id"))), None)
        if cu is None:
            return jsonify({"error": "not found"}), 404
        item = {"id": "catchup:" + cu["id"], "kind": "task", "course_id": cu.get("course_id") or None,
                "course_name": cu.get("course_name", ""), "label": cu["label"], "time": None,
                "zoom_url": None, "url": None, "optional": False, "submittable": True,
                "content_id": cu["id"], "done_canvas": False, "source": "manual", "catch_up": cu}
        draft["catch_up"] = [c for c in draft["catch_up"] if c is not cu]
        draft["items"] = sort_items(draft["items"] + [item])
        store.save_draft(store.data_dir(), date, draft)
    return jsonify(item), 201


@review_bp.route("/api/review/rebuild", methods=["POST"])
@parent_required
def api_rebuild():
    date = _date_arg()
    fresh = _build_draft(date)
    with _lock:
        fresh = _merge_manual(fresh, store.load_draft(store.data_dir(), date))
        store.save_draft(store.data_dir(), date, fresh)
    return jsonify(fresh)


@review_bp.route("/api/review/publish", methods=["POST"])
@parent_required
def api_publish():
    date = _date_arg(request.get_json() or {})
    draft = get_or_build_draft(date)
    store.publish(store.data_dir(), date, draft["items"], by=request.remote_addr or "parent")
    return jsonify(store.load_published(store.data_dir(), date))
