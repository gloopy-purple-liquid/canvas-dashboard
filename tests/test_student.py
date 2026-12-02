from unittest.mock import patch

import pytest

import store
from app import app as flask_app

WED = "2026-12-02"
SAT = "2026-12-05"


def _it(id, kind="task", optional=False, done_canvas=False, **kw):
    return {"id": id, "kind": kind, "course_id": "7", "course_name": "Sci", "label": id,
            "time": kw.get("time"), "zoom_url": kw.get("zoom_url"), "url": None, "optional": optional,
            "submittable": False, "content_id": None, "done_canvas": done_canvas, "source": "canvas"}


@pytest.fixture
def ctx(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    flask_app.config["TESTING"] = True
    with patch("student.refresh_done_canvas", side_effect=lambda date, items: items), \
         flask_app.test_client() as c:
        yield c, str(tmp_path)


def test_today_pending_when_unpublished_draft(ctx):
    c, d = ctx
    store.save_draft(d, WED, {"items": [_it("a")], "error": None, "built_at": ""})
    assert c.get(f"/api/today?date={WED}").get_json() == {"status": "pending"}


def test_today_none_on_empty_weekend(ctx):
    c, d = ctx
    assert c.get(f"/api/today?date={SAT}").get_json() == {"status": "none"}
    store.save_draft(d, WED, {"items": [], "error": None, "built_at": ""})
    assert c.get(f"/api/today?date={WED}").get_json() == {"status": "none"}


def test_today_ready_merges_checks_and_canvas_done(ctx):
    c, d = ctx
    store.publish(d, WED, [_it("a"), _it("b", done_canvas=True), _it("c")], by="t")
    store.set_check(d, WED, "a", True)
    body = c.get(f"/api/today?date={WED}").get_json()
    assert body["status"] == "ready"
    assert {i["id"]: i["done"] for i in body["items"]} == {"a": True, "b": True, "c": False}
    assert body["remaining"] == 1
    assert body["settings"] == {"student_name": "", "pet_name": ""}


def test_remaining_excludes_optional_and_done(ctx):
    c, d = ctx
    store.publish(d, WED, [_it("a", optional=True), _it("b"), _it("k", kind="class", time="9:00 AM")], by="t")
    assert c.get(f"/api/today?date={WED}").get_json()["remaining"] == 2


def test_check_toggles_and_unknown_id_404(ctx):
    c, d = ctx
    store.publish(d, WED, [_it("a")], by="t")
    assert c.post("/api/today/check", json={"date": WED, "id": "a", "done": True}).status_code == 200
    assert store.load_checks(d, WED) == {"a"}
    assert c.post("/api/today/check", json={"date": WED, "id": "zzz", "done": True}).status_code == 404


def test_republish_keeps_checks_for_surviving_ids(ctx):
    c, d = ctx
    store.publish(d, WED, [_it("a"), _it("b")], by="t")
    c.post("/api/today/check", json={"date": WED, "id": "a", "done": True})
    store.publish(d, WED, [_it("a"), _it("c")], by="t")
    items = {i["id"]: i["done"] for i in c.get(f"/api/today?date={WED}").get_json()["items"]}
    assert items == {"a": True, "c": False}
    store.publish(d, WED, [_it("c")], by="t")
    body = c.get(f"/api/today?date={WED}").get_json()
    assert [i["id"] for i in body["items"]] == ["c"]
    assert body["remaining"] == 1


def test_dashboard_moved(ctx):
    c, _ = ctx
    assert b"<title>Canvas Dashboard</title>" in c.get("/dashboard").data
    assert b'id="student-day"' in c.get("/").data


def test_refresh_done_canvas_marks_submitted_and_survives_errors(monkeypatch):
    import student
    student._cache.clear()
    items = [dict(_it("x"), submittable=True, content_id="55"),
             dict(_it("y"), submittable=True, content_id="66")]

    def details(cid, aid):
        if aid == "66":
            raise RuntimeError("boom")
        return {"workflow_state": "submitted"}

    with patch("app.canvas_client") as cc:
        cc.get_submission_details.side_effect = details
        out = student.refresh_done_canvas(WED, items)
        assert [i["done_canvas"] for i in out] == [True, False]
        student.refresh_done_canvas(WED, items)  # cached: no new calls
        assert cc.get_submission_details.call_count == 2


def test_today_pending_when_draft_has_error(ctx):
    c, d = ctx
    store.save_draft(d, WED, {"items": [], "error": "401 Unauthorized", "built_at": ""})
    assert c.get(f"/api/today?date={WED}").get_json() == {"status": "pending"}


def test_today_rejects_bad_date(ctx):
    c, d = ctx
    store.save_draft(d, SAT, {"items": [_it("a")], "error": None, "built_at": ""})
    assert c.get("/api/today?date=../drafts/2026-12-05").status_code == 400
    assert c.post("/api/today/check", json={"date": "../drafts/2026-12-05", "id": "a", "done": True}).status_code == 400
    assert store.load_draft(d, SAT)["items"][0]["id"] == "a"
