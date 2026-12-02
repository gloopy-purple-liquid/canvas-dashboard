"""Student-facing day view: only ever shows the published list."""
import threading
import time
from datetime import date as date_cls

from flask import Blueprint, abort, jsonify, render_template, request

import store
from day_items import is_iso_date, local_today

student_bp = Blueprint("student", __name__)
_cache = {}  # date -> (fetched_at, {content_id: submitted})
_cache_lock = threading.Lock()
CACHE_SECONDS = 600


def _submitted(course_id, content_id):
    import app as app_module
    s = app_module.canvas_client.get_submission_details(course_id, content_id)
    state = s.get("workflow_state", "unsubmitted")
    return state in ("submitted", "graded", "pending_review", "excused") or bool(s.get("submitted_at"))


def refresh_done_canvas(date, items):
    with _cache_lock:
        hit = _cache.get(date)
        fresh = hit is not None and time.time() - hit[0] < CACHE_SECONDS
        status = dict(hit[1]) if hit else {}
    if not fresh:
        for i in items:
            if i.get("submittable") and i.get("content_id"):
                try:
                    status[i["content_id"]] = _submitted(i.get("course_id"), i["content_id"])
                except Exception:
                    pass
        with _cache_lock:
            _cache[date] = (time.time(), status)
    out = []
    for i in items:
        cid = i.get("content_id")
        out.append({**i, "done_canvas": status.get(cid, i.get("done_canvas", False)) if cid else i.get("done_canvas", False)})
    return out


def _date_arg(body=None):
    value = (body or {}).get("date") or request.args.get("date") or local_today()
    if not is_iso_date(value):
        abort(400, description="date must be YYYY-MM-DD")
    return value


@student_bp.route("/")
def student_page():
    return render_template("student.html", settings=store.load_settings(store.data_dir()))


@student_bp.route("/api/today")
def api_today():
    date = _date_arg()
    d = store.data_dir()
    published = store.load_published(d, date)
    if published is None:
        draft = store.load_draft(d, date)
        weekend = date_cls.fromisoformat(date).weekday() >= 5
        empty = draft is not None and not draft["items"] and not draft.get("error")
        if empty or (draft is None and weekend):
            return jsonify({"status": "none"})
        return jsonify({"status": "pending"})
    checks = store.load_checks(d, date)
    items = [{**i, "done": i["id"] in checks or bool(i.get("done_canvas"))}
             for i in refresh_done_canvas(date, published["items"])]
    remaining = sum(1 for i in items if not i["done"] and not i.get("optional"))
    return jsonify({"status": "ready", "date": date, "items": items, "remaining": remaining,
                    "settings": store.load_settings(d)})


@student_bp.route("/api/today/check", methods=["POST"])
def api_check():
    body = request.get_json() or {}
    date = _date_arg(body)
    published = store.load_published(store.data_dir(), date) or {"items": []}
    if not any(i["id"] == body.get("id") for i in published["items"]):
        return jsonify({"error": "not found"}), 404
    store.set_check(store.data_dir(), date, body["id"], bool(body.get("done")))
    return jsonify({"ok": True})
