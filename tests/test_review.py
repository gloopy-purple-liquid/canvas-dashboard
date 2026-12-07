import json
import os
from unittest.mock import patch

import pytest

import store
from app import app as flask_app

D = "2026-12-02"  # a Wednesday


def _day(schedule=(), tasks=()):
    return {"date": D, "homepage_available": True, "schedule": list(schedule),
            "tasks": list(tasks), "assignments": [], "today_start_utc": ""}


ONE_CLASS = _day(schedule=[{"time": "10:00 AM", "title": "Sci — Live Class", "zoom_url": "https://z/1",
                            "course_id": "7", "course_name": "Sci"}])


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("REVIEW_PIN", "1234")
    flask_app.config["TESTING"] = True
    with flask_app.test_client() as c:
        yield c


def _login(c):
    return c.post("/review/login", data={"pin": "1234"})


def _misses(tmp_path):
    p = os.path.join(str(tmp_path), "misses.jsonl")
    if not os.path.exists(p):
        return []
    return [json.loads(l) for l in open(p).read().splitlines()]


def test_review_api_requires_pin(client):
    assert client.get(f"/api/review?date={D}").status_code == 401
    assert _login(client).status_code == 302
    with patch("app.build_day", return_value=_day()), patch("app.canvas_client"):
        assert client.get(f"/api/review?date={D}").status_code == 200


def test_wrong_pin_rejected(client):
    assert client.post("/review/login", data={"pin": "0000"}).status_code == 401
    assert client.get(f"/api/review?date={D}").status_code == 401


@patch("app.canvas_client")
def test_review_builds_and_saves_draft(mock_client, client, tmp_path):
    mock_client.get_active_courses.return_value = [{"id": 7, "name": "Sci"}]
    _login(client)
    with patch("app.build_day", return_value=ONE_CLASS) as bd:
        r1 = client.get(f"/api/review?date={D}").get_json()
        r2 = client.get(f"/api/review?date={D}").get_json()
    assert bd.call_count == 1
    assert len(r1["draft"]["items"]) == 1
    assert r2["draft"]["items"] == r1["draft"]["items"]
    assert r1["published"] is None
    assert r1["courses"] == [{"id": "7", "name": "Sci"}]
    assert store.load_draft(str(tmp_path), D)["items"][0]["id"] == "class:7:10:00 AM"


@patch("app.canvas_client")
def test_review_draft_survives_canvas_failure(mock_client, client):
    mock_client.get_active_courses.side_effect = RuntimeError("401 token expired")
    _login(client)
    with patch("app.build_day", side_effect=RuntimeError("401 token expired")):
        resp = client.get(f"/api/review?date={D}")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["draft"]["items"] == []
    assert "token expired" in body["draft"]["error"]
    assert body["courses"] == []


@patch("app.canvas_client")
def test_add_item_logs_miss_with_homepage(mock_client, client, tmp_path):
    mock_client.get_active_courses.return_value = [{"id": 7, "name": "Sci"}]
    mock_client.get_zoom_url.return_value = "https://z/7"
    mock_client.get_front_page.return_value = {"title": "W01 Home", "body": "<div id='tab3'>x</div>"}
    _login(client)
    with patch("app.build_day", return_value=_day()):
        resp = client.post("/api/review/items", json={
            "date": D, "kind": "class", "course_id": "7", "label": "Sci live", "time": "1:00 PM"})
    assert resp.status_code == 201
    item = resp.get_json()
    assert item["zoom_url"] == "https://z/7"
    assert item["source"] == "manual"
    assert item["id"].startswith("manual:")
    assert item["course_name"] == "Sci"
    assert store.load_draft(str(tmp_path), D)["items"][-1]["id"] == item["id"]
    misses = _misses(tmp_path)
    assert len(misses) == 1
    assert misses[0]["type"] == "missing"
    assert misses[0]["homepage_title"] == "W01 Home"


@patch("app.canvas_client")
def test_add_item_requires_label(mock_client, client):
    _login(client)
    with patch("app.build_day", return_value=_day()):
        resp = client.post("/api/review/items", json={"date": D, "kind": "task", "course_id": "7", "label": " "})
    assert resp.status_code == 400


@patch("app.canvas_client")
def test_edit_item(mock_client, client, tmp_path):
    _login(client)
    with patch("app.build_day", return_value=ONE_CLASS):
        client.get(f"/api/review?date={D}")
    resp = client.patch("/api/review/items/class:7:10:00 AM", json={"date": D, "time": "10:30 AM"})
    assert resp.status_code == 200
    assert store.load_draft(str(tmp_path), D)["items"][0]["time"] == "10:30 AM"
    assert client.patch("/api/review/items/nope", json={"date": D, "label": "x"}).status_code == 404


@patch("app.canvas_client")
def test_delete_canvas_item_logs_extra_manual_does_not(mock_client, client, tmp_path):
    mock_client.get_front_page.return_value = None
    _login(client)
    with patch("app.build_day", return_value=ONE_CLASS):
        client.get(f"/api/review?date={D}")
        manual = client.post("/api/review/items", json={"date": D, "kind": "task", "course_id": "7",
                                                       "label": "Read ch 2"}).get_json()
    assert client.delete(f"/api/review/items/class:7:10:00 AM?date={D}").status_code == 200
    assert client.delete(f"/api/review/items/{manual['id']}?date={D}").status_code == 200
    types = [m["type"] for m in _misses(tmp_path)]
    assert types == ["missing", "extra"]
    assert store.load_draft(str(tmp_path), D)["items"] == []


@patch("app.canvas_client")
def test_rebuild_keeps_manual_items(mock_client, client, tmp_path):
    mock_client.get_front_page.return_value = None
    _login(client)
    with patch("app.build_day", return_value=_day()):
        client.get(f"/api/review?date={D}")
        client.post("/api/review/items", json={"date": D, "kind": "task", "course_id": "7", "label": "Extra"})
    with patch("app.build_day", return_value=ONE_CLASS):
        assert client.post(f"/api/review/rebuild?date={D}").status_code == 200
    labels = [i["label"] for i in store.load_draft(str(tmp_path), D)["items"]]
    assert labels == ["Sci — Live Class", "Extra"]


@patch("app.canvas_client")
def test_publish_copies_draft_items(mock_client, client, tmp_path):
    _login(client)
    with patch("app.build_day", return_value=ONE_CLASS):
        client.get(f"/api/review?date={D}")
    assert client.post("/api/review/publish", json={"date": D}).status_code == 200
    pub = store.load_published(str(tmp_path), D)
    assert [i["id"] for i in pub["items"]] == ["class:7:10:00 AM"]


def test_review_page_redirects_to_login_without_session(client):
    resp = client.get("/review")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/review/login")
    assert client.get("/review/login").status_code == 200


def test_review_page_renders_with_session(client):
    _login(client)
    resp = client.get("/review")
    assert resp.status_code == 200
    assert b"Send to student" in resp.data


@patch("app.canvas_client")
def test_print_shows_published_items(mock_client, client, tmp_path):
    store.publish(str(tmp_path), D, [
        {"id": "a", "kind": "class", "course_name": "Sci", "label": "Sci live", "time": "10:00 AM"},
        {"id": "b", "kind": "task", "course_name": "Math", "label": "Worksheet 4", "time": None},
    ], by="t")
    _login(client)
    html = client.get(f"/print?date={D}").get_data(as_text=True)
    assert "Sci live" in html and "Worksheet 4" in html
    assert "DRAFT" not in html


@patch("app.canvas_client")
def test_print_falls_back_to_draft_with_banner(mock_client, client):
    _login(client)
    with patch("app.build_day", return_value=ONE_CLASS):
        html = client.get(f"/print?date={D}").get_data(as_text=True)
    assert "DRAFT" in html
    assert "Sci — Live Class" in html


def test_review_rejects_bad_date(client, tmp_path):
    _login(client)
    assert client.get("/api/review?date=../../escaped").status_code == 400
    assert not (tmp_path.parent.parent / "escaped.json").exists()


@patch("app.canvas_client")
def test_added_classes_sorted_and_time_normalized(mock_client, client, tmp_path):
    mock_client.get_front_page.return_value = None
    mock_client.get_zoom_url.return_value = None
    _login(client)
    late = _day(schedule=[{"time": "1:00 PM", "title": "Late", "zoom_url": None,
                           "course_id": "7", "course_name": "Sci"}])
    with patch("app.build_day", return_value=late):
        client.get(f"/api/review?date={D}")
        added = client.post("/api/review/items", json={"date": D, "kind": "class", "course_id": "8",
                                                       "label": "Early", "time": "9am"}).get_json()
    assert added["time"] == "9:00 AM"
    labels = [i["label"] for i in store.load_draft(str(tmp_path), D)["items"]]
    assert labels == ["Early", "Late"]
    client.patch(f"/api/review/items/{added['id']}", json={"date": D, "time": "2:30pm"})
    items = store.load_draft(str(tmp_path), D)["items"]
    assert [i["label"] for i in items] == ["Late", "Early"]
    assert items[1]["time"] == "2:30 PM"


@patch("app.canvas_client")
def test_error_draft_retried_later_keeping_manual_items(mock_client, client, tmp_path):
    mock_client.get_front_page.return_value = None
    _login(client)
    with patch("app.build_day", side_effect=RuntimeError("401")):
        client.get(f"/api/review?date={D}")
        client.post("/api/review/items", json={"date": D, "kind": "task", "course_id": "7", "label": "Mine"})
    d = store.load_draft(str(tmp_path), D)
    d["built_at"] = "2000-01-01T00:00:00+00:00"  # long ago
    store.save_draft(str(tmp_path), D, d)
    with patch("app.build_day", return_value=ONE_CLASS):
        body = client.get(f"/api/review?date={D}").get_json()
    assert body["draft"]["error"] is None
    assert [i["label"] for i in body["draft"]["items"]] == ["Sci — Live Class", "Mine"]


def _asg(aid, due):
    return {"id": aid, "course_id": "7", "title": f"A{aid}", "course_name": "Sci",
            "due_at": due, "points_possible": 1}


@patch("app.canvas_client")
def test_draft_drops_past_due_unless_missing(mock_client, client):
    day = _day()
    day["today_start_utc"] = "2026-12-02T08:00:00Z"
    day["assignments"] = [_asg("1", "2026-11-25T07:59:00Z"),   # past due, submitted
                          _asg("2", "2026-11-26T07:59:00Z"),   # past due, missing
                          _asg("3", "2026-12-03T07:59:00Z"),   # due today
                          _asg("4", None)]                      # no due date
    mock_client.get_missing_assignments.return_value = [{"id": 2, "course_id": 7, "name": "A2"}]
    _login(client)
    with patch("app.build_day", return_value=day):
        items = client.get(f"/api/review?date={D}").get_json()["draft"]["items"]
    assert [i["id"] for i in items] == ["asg:3", "asg:4"]
    assert not items[0].get("late")


@patch("app.canvas_client")
def test_draft_drops_past_due_when_missing_lookup_fails(mock_client, client):
    day = _day()
    day["today_start_utc"] = "2026-12-02T08:00:00Z"
    day["assignments"] = [_asg("1", "2026-11-25T07:59:00Z"), _asg("3", "2026-12-03T07:59:00Z")]
    mock_client.get_missing_assignments.side_effect = RuntimeError("boom")
    _login(client)
    with patch("app.build_day", return_value=day):
        draft = client.get(f"/api/review?date={D}").get_json()["draft"]
    assert [i["id"] for i in draft["items"]] == ["asg:3"]
    assert draft["error"] is None


@patch("app.canvas_client")
def test_draft_drops_items_matching_ignored_title_patterns(mock_client, client):
    day = _day(tasks=[{"course_id": "9", "course_name": "PE", "items": [
        {"title": "COMPLETE - your exercise time for the day"}, {"title": "Workout log"}]}])
    day["assignments"] = [_asg("5", None) | {"title": "W13: 12/2 Math Notes Upload "},
                          _asg("6", None) | {"title": "Multiply Mixed Numbers IXL"}]
    _login(client)
    with patch("app.build_day", return_value=day), \
         patch("app._load_ignore", return_value={"title_patterns": ["math notes upload", "Exercise Time"]}):
        items = client.get(f"/api/review?date={D}").get_json()["draft"]["items"]
    assert [i["label"] for i in items] == ["Workout log", "Multiply Mixed Numbers IXL"]


@patch("app.canvas_client")
def test_draft_skips_continue_items(mock_client, client):
    day = _day(tasks=[{"course_id": "9", "course_name": "Hum", "items": [
        {"title": "Narrative Pt 3: Final Draft", "type_label": "continue"},
        {"title": "Independent Reading", "type_label": "reading"}]}])
    _login(client)
    with patch("app.build_day", return_value=day):
        items = client.get(f"/api/review?date={D}").get_json()["draft"]["items"]
    assert [i["label"] for i in items] == ["Independent Reading"]


@patch("app.canvas_client")
def test_draft_drops_homepage_tasks_that_duplicate_assignments(mock_client, client):
    day = _day(tasks=[{"course_id": "7", "course_name": "Sci", "items": [
        {"title": "EXIT TICKET"}, {"title": "W13 - Narrative Pt 3: Final Draft"},
        {"title": "W13:12/4 Word Problem"}, {"title": "Independent Reading"}]}])
    day["assignments"] = [_asg("1", None) | {"title": "W13: Exit Ticket"},
                          _asg("2", None) | {"title": "W13 Narrative Pt 3: Final Draft"},
                          _asg("3", None) | {"title": "W13:12/4 Word Problem"},
                          _asg("4", None) | {"title": "Exit Ticket", "course_id": "8"}]
    _login(client)
    with patch("app.build_day", return_value=day):
        items = client.get(f"/api/review?date={D}").get_json()["draft"]["items"]
    assert [i["id"] for i in items if i["id"].startswith("task:")] == [
        next(i["id"] for i in items if i["label"] == "Independent Reading")]
    assert [i["id"] for i in items if i["id"].startswith("asg:")] == ["asg:1", "asg:2", "asg:3", "asg:4"]


@patch("app.canvas_client")
def test_draft_skips_live_classes_for_ignored_class_courses(mock_client, client):
    day = _day(schedule=[{"time": None, "title": "AI — Live Class", "course_id": "12", "course_name": "AI"},
                         {"time": "10:00 AM", "title": "Sci — Live Class", "course_id": "7", "course_name": "Sci"}])
    day["assignments"] = [_asg("1", None) | {"course_id": "12"}]
    _login(client)
    with patch("app.build_day", return_value=day), \
         patch("app._load_ignore", return_value={"class_course_ids": ["12"]}):
        items = client.get(f"/api/review?date={D}").get_json()["draft"]["items"]
    assert [i["id"] for i in items] == ["class:7:10:00 AM", "asg:1"]


@patch("app.canvas_client")
def test_draft_dedupes_when_homepage_title_extends_assignment_title(mock_client, client):
    day = _day(tasks=[{"course_id": "7", "course_name": "Adv", "items": [
        {"title": "W13 Gratitude Discussion and follow- up- don't forgot to respond!"},
        {"title": "Quiz"}]}])
    day["assignments"] = [_asg("1", None) | {"title": "W13 Gratitude Discussion and follow- up"},
                          _asg("2", None) | {"title": "Quiz 2 review"}]
    _login(client)
    with patch("app.build_day", return_value=day):
        labels = [i["label"] for i in client.get(f"/api/review?date={D}").get_json()["draft"]["items"]]
    assert labels == ["Quiz", "W13 Gratitude Discussion and follow- up", "Quiz 2 review"]


@patch("app.canvas_client")
def test_draft_dedupes_homepage_action_label_prefix(mock_client, client):
    """PE homepage 'SUBMIT : WSQ' is the same work as assignment 'W14: WSQ'."""
    day = _day(tasks=[{"course_id": "7", "course_name": "PE", "items": [
        {"title": "SUBMIT : WSQ"}, {"title": "ATTEND: Office hours"}]}])
    day["assignments"] = [_asg("1", None) | {"title": "W14: WSQ"}]
    _login(client)
    with patch("app.build_day", return_value=day):
        labels = [i["label"] for i in client.get(f"/api/review?date={D}").get_json()["draft"]["items"]]
    assert labels == ["ATTEND: Office hours", "W14: WSQ"]


@patch("app.canvas_client")
def test_catch_ups_go_to_parent_only_list(mock_client, client):
    day = _day()
    day["today_start_utc"] = "2026-12-02T08:00:00Z"
    day["assignments"] = [_asg("2", "2026-11-26T07:59:00Z"),
                          _asg("9", "2026-11-26T07:59:00Z") | {"title": "W13 Math Notes Upload"}]
    mock_client.get_missing_assignments.return_value = [{"id": 2}, {"id": 9}]
    _login(client)
    with patch("app.build_day", return_value=day), \
         patch("app._load_ignore", return_value={"title_patterns": ["math notes upload"]}):
        draft = client.get(f"/api/review?date={D}").get_json()["draft"]
    assert draft["items"] == []
    assert draft["catch_up"] == [{"id": "2", "course_id": "7", "course_name": "Sci", "label": "A2",
                                  "due_at": "2026-11-26T07:59:00Z"}]


def test_stale_draft_rebuilt_when_fresh_requested(client, tmp_path):
    import review
    store.save_draft(str(tmp_path), D, {"items": [{"id": "old", "kind": "task", "source": "canvas"},
                                               {"id": "m1", "kind": "task", "source": "manual"}],
                                     "error": None, "built_at": "2026-12-01T23:00:00+00:00"})
    with patch("review._build_draft", return_value={"items": [{"id": "new", "kind": "task"}],
                                                    "error": None, "built_at": "2026-12-02T14:30:00+00:00"}) as b:
        assert [i["id"] for i in review.get_or_build_draft(D)["items"]] == ["old", "m1"]
        b.assert_not_called()
        assert [i["id"] for i in review.get_or_build_draft(D, fresh=True)["items"]] == ["new", "m1"]
        store.save_draft(str(tmp_path), D, {"items": [], "error": None,
                                            "built_at": "2026-12-02T14:31:00+00:00"})
        review.get_or_build_draft(D, fresh=True)
    assert b.call_count == 1


CU = {"id": "805196", "course_id": "7", "course_name": "Sci",
      "label": "Quarter 2 Communicate with my Teacher", "due_at": "2026-12-05T07:59:59Z"}


def _catch_up_day():
    day = _day()
    day["today_start_utc"] = "2026-12-02T08:00:00Z"
    day["assignments"] = [_asg("805196", "2026-12-01T07:59:00Z") | {"title": CU["label"]}]
    return day


@patch("app.canvas_client")
def test_parent_adds_catch_up_to_student_list(mock_client, client):
    mock_client.get_missing_assignments.return_value = [{"id": 805196}]
    _login(client)
    with patch("app.build_day", return_value=_catch_up_day()):
        client.get(f"/api/review?date={D}")
        r = client.post("/api/review/catch-up", json={"date": D, "id": "805196"})
        assert r.status_code == 201
        draft = client.get(f"/api/review?date={D}").get_json()["draft"]
    assert [i["label"] for i in draft["items"]] == [CU["label"]]
    assert draft["items"][0]["course_name"] == "Sci"
    assert draft["catch_up"] == []


@patch("app.canvas_client")
def test_added_catch_up_survives_rebuild_without_reappearing_as_catch_up(mock_client, client):
    mock_client.get_missing_assignments.return_value = [{"id": 805196}]
    _login(client)
    with patch("app.build_day", return_value=_catch_up_day()):
        client.get(f"/api/review?date={D}")
        client.post("/api/review/catch-up", json={"date": D, "id": "805196"})
        draft = client.post(f"/api/review/rebuild?date={D}").get_json()
    assert [i["label"] for i in draft["items"]] == [CU["label"]]
    assert draft["catch_up"] == []


@patch("app.canvas_client")
def test_removing_added_catch_up_puts_it_back_in_catch_up(mock_client, client):
    mock_client.get_missing_assignments.return_value = [{"id": 805196}]
    _login(client)
    with patch("app.build_day", return_value=_catch_up_day()):
        client.get(f"/api/review?date={D}")
        item = client.post("/api/review/catch-up", json={"date": D, "id": "805196"}).get_json()
        client.delete(f"/api/review/items/{item['id']}?date={D}")
        draft = client.get(f"/api/review?date={D}").get_json()["draft"]
    assert draft["items"] == []
    assert [c["id"] for c in draft["catch_up"]] == ["805196"]


@patch("app.canvas_client")
def test_unknown_catch_up_is_404(mock_client, client):
    _login(client)
    with patch("app.build_day", return_value=_day()):
        assert client.post("/api/review/catch-up", json={"date": D, "id": "nope"}).status_code == 404


@patch("app.canvas_client")
def test_parent_note_on_item_kept_on_rebuild_and_printed(mock_client, client):
    _login(client)
    with patch("app.build_day", return_value=ONE_CLASS):
        item = client.get(f"/api/review?date={D}").get_json()["draft"]["items"][0]
        r = client.patch(f"/api/review/items/{item['id']}", json={"date": D, "note": " can be email or text "})
        assert r.get_json()["note"] == "can be email or text"
        draft = client.post(f"/api/review/rebuild?date={D}").get_json()
        assert draft["items"][0]["note"] == "can be email or text"
        html = client.get(f"/print?date={D}").get_data(as_text=True)
    assert "can be email or text" in html


@patch("app.canvas_client")
def test_manual_item_with_note(mock_client, client):
    mock_client.get_active_courses.return_value = []
    mock_client.get_front_page.return_value = None
    _login(client)
    with patch("app.build_day", return_value=_day()):
        item = client.post("/api/review/items", json={"date": D, "kind": "task", "label": "Gratitude",
                                                      "note": "Work on with Mom"}).get_json()
    assert item["note"] == "Work on with Mom"
