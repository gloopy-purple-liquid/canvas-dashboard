from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
import requests

import notify
import scheduler
import store

LA = ZoneInfo("America/Los_Angeles")
WED = "2026-12-02"


def at(hhmm, day=WED):
    h, m = map(int, hhmm.split(":"))
    y, mo, d = map(int, day.split("-"))
    return datetime(y, mo, d, h, m, tzinfo=LA)


def _cls(id, time, zoom="https://z/1"):
    return {"id": id, "kind": "class", "course_id": "7", "course_name": "Sci", "label": "Sci live",
            "time": time, "zoom_url": zoom, "optional": False, "done_canvas": False, "source": "canvas"}


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("HA_PARENT_NOTIFY", "mobile_app_a, mobile_app_b")
    monkeypatch.delenv("HA_STUDENT_NOTIFY", raising=False)
    monkeypatch.setenv("PUBLIC_URL", "http://nas:5001")
    monkeypatch.setenv("TZ_NAME", "America/Los_Angeles")
    for k in ("DRAFT_TIME", "CHECK_DEADLINE", "CLASS_LEAD_MIN"):
        monkeypatch.delenv(k, raising=False)
    return str(tmp_path)


def _draft(items):
    return {"items": items, "error": None, "built_at": ""}


def keys(due):
    return [d[0] for d in due]


def test_draft_ready_once_after_time(env):
    with patch("scheduler.get_or_build_draft", return_value=_draft([_cls("c", "10:00 AM")])) as g:
        assert scheduler.due_notifications(at("06:29"), env) == []
        g.assert_not_called()
        due = scheduler.due_notifications(at("06:31"), env)
        assert [(d[0], d[1]) for d in due] == [("draft_ready:mobile_app_a", "mobile_app_a"),
                                              ("draft_ready:mobile_app_b", "mobile_app_b")]
        assert due[0][4] == "http://nas:5001/review"
        for k in keys(due):
            store.mark_sent(env, WED, k)
        assert scheduler.due_notifications(at("06:32"), env) == []


def test_no_parent_nags_when_draft_empty(env):
    with patch("scheduler.get_or_build_draft", return_value=_draft([])):
        assert scheduler.due_notifications(at("09:00"), env) == []


def test_no_nags_when_published(env):
    store.publish(env, WED, [_cls("c", "3:00 PM")], by="t")
    with patch("scheduler.get_or_build_draft", return_value=_draft([_cls("c", "3:00 PM")])):
        assert scheduler.due_notifications(at("09:00"), env) == []


def test_deadline_nudge_after_830(env):
    with patch("scheduler.get_or_build_draft", return_value=_draft([_cls("c", "10:00 AM")])):
        before = keys(scheduler.due_notifications(at("08:29"), env))
        after = keys(scheduler.due_notifications(at("08:31"), env))
    assert not any(k.startswith("deadline") for k in before)
    assert "deadline:mobile_app_a" in after


def test_class_prompt_window(env, monkeypatch):
    monkeypatch.setenv("HA_STUDENT_NOTIFY", "mobile_app_kid")
    store.publish(env, WED, [_cls("c1", "10:00 AM")], by="t")
    with patch("scheduler.get_or_build_draft", return_value=_draft([_cls("c1", "10:00 AM")])):
        assert scheduler.due_notifications(at("09:54"), env) == []
        due = scheduler.due_notifications(at("09:56"), env)
        assert scheduler.due_notifications(at("10:01"), env) == []
    assert keys(due) == ["class:c1"]
    key, service, title, message, url = due[0]
    assert service == "mobile_app_kid"
    assert message == "Sci in 4 min. Time to head to your Chromebook."
    assert url == "https://z/1"


def test_class_prompt_skipped_without_student_service(env):
    store.publish(env, WED, [_cls("c1", "10:00 AM")], by="t")
    with patch("scheduler.get_or_build_draft", return_value=_draft([_cls("c1", "10:00 AM")])):
        assert scheduler.due_notifications(at("09:57"), env) == []


def test_unparseable_class_time_skipped(env, monkeypatch):
    monkeypatch.setenv("HA_STUDENT_NOTIFY", "mobile_app_kid")
    store.publish(env, WED, [_cls("c1", "TBD"), _cls("c2", None)], by="t")
    with patch("scheduler.get_or_build_draft", return_value=_draft([_cls("c1", "TBD")])):
        assert scheduler.due_notifications(at("09:57"), env) == []


def test_weekend_no_notifications(env, monkeypatch):
    monkeypatch.setenv("HA_STUDENT_NOTIFY", "mobile_app_kid")
    with patch("scheduler.get_or_build_draft") as g:
        assert scheduler.due_notifications(at("09:00", "2026-12-05"), env) == []
        g.assert_not_called()


def test_ha_notify_returns_false_on_error(monkeypatch):
    monkeypatch.setenv("HA_URL", "http://ha:8123")
    monkeypatch.setenv("HA_TOKEN", "t")
    with patch("notify.requests.post", side_effect=requests.ConnectionError("down")):
        assert notify.ha_notify("mobile_app_a", "T", "M", None) is False


def test_ha_notify_posts_payload(monkeypatch):
    monkeypatch.setenv("HA_URL", "http://ha:8123/")
    monkeypatch.setenv("HA_TOKEN", "t")
    with patch("notify.requests.post") as post:
        post.return_value.ok = True
        assert notify.ha_notify("mobile_app_a", "T", "M", "http://x") is True
    args, kwargs = post.call_args
    assert args[0] == "http://ha:8123/api/services/notify/mobile_app_a"
    assert kwargs["headers"]["Authorization"] == "Bearer t"
    assert kwargs["json"] == {"title": "T", "message": "M", "data": {"url": "http://x", "clickAction": "http://x"}}


def test_tick_marks_sent_only_on_success(env):
    due = [("k1", "s", "T", "M", None), ("k2", "s", "T", "M", None)]
    with patch("scheduler.due_notifications", return_value=due), \
         patch("scheduler.ha_notify", side_effect=[True, False]):
        scheduler.tick(at("09:00"), env)
    assert store.load_sent(env, WED) == {"k1"}


def test_parents_alerted_when_canvas_failed(env):
    with patch("scheduler.get_or_build_draft",
               return_value={"items": [], "error": "401 Unauthorized", "built_at": ""}):
        due = scheduler.due_notifications(at("06:31"), env)
    assert keys(due) == ["draft_error:mobile_app_a", "draft_error:mobile_app_b"]
    assert "Canvas" in due[0][3]


def test_draft_ready_mentions_catch_ups_and_asks_fresh(env):
    d = _draft([_cls("c", "10:00 AM")]) | {"catch_up": [{"label": "A"}, {"label": "B"}]}
    with patch("scheduler.get_or_build_draft", return_value=d) as g:
        due = scheduler.due_notifications(at("06:31"), env)
    g.assert_called_with(WED, fresh=True)
    assert due[0][3] == "Today's list is ready to check (2 catch-ups for you)"
