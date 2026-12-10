from day_items import day_to_items


def _task(title, content_id=None, submitted=False, optional=False):
    return {
        "title": title, "url": "https://school.instructure.com/x", "type_label": "start",
        "optional": optional, "submittable": content_id is not None,
        "content_id": content_id, "submitted": submitted, "graded": False, "grade": None,
    }


def _day(schedule=(), tasks=(), assignments=()):
    return {"date": "2026-12-02", "homepage_available": True, "schedule": list(schedule),
            "tasks": list(tasks), "assignments": list(assignments), "today_start_utc": ""}


def test_day_to_items_flattens_schedule_tasks_assignments():
    day = _day(
        schedule=[{"time": "10:00 AM", "title": "Science — Live Class", "zoom_url": "https://z/1",
                   "course_id": "7", "course_name": "Science"}],
        tasks=[{"course_id": "7", "course_name": "Science 6 Q1-Q1-1(A-E) 5-6(B,D)-Smith",
                "items": [_task("Lab report", content_id="55", submitted=True)]}],
        assignments=[{"id": "456", "course_id": "8", "title": "Math HW", "course_name": "Math",
                      "due_at": "2026-12-03T07:59:00Z", "points_possible": 10}],
    )
    items = day_to_items(day)
    assert [i["kind"] for i in items] == ["class", "task", "task"]
    assert [i["id"] for i in items] == ["class:7:10:00 AM", "task:7:55", "asg:456"]
    assert items[1]["done_canvas"] is True
    assert items[1]["course_name"] == "Science 6"
    assert items[0]["zoom_url"] == "https://z/1"
    assert items[2]["done_canvas"] is False
    assert all(i["source"] == "canvas" for i in items)


def test_day_to_items_ids_stable_without_content_id():
    def ids(title):
        return day_to_items(_day(tasks=[{"course_id": "7", "course_name": "Sci",
                                         "items": [_task(title)]}]))[0]["id"]
    assert ids("Read chapter 3") == ids("Read chapter 3")
    assert ids("Read chapter 3") != ids("Read chapter 4")
    assert ids("Read chapter 3").startswith("task:7:")


def test_day_to_items_manual_schedule_entry_uses_manual_id():
    day = _day(schedule=[{"time": "1:00 PM", "title": "Club", "zoom_url": None,
                          "manual": True, "manual_id": "abc"}])
    items = day_to_items(day)
    assert items[0]["id"] == "class:abc:1:00 PM"
    assert items[0]["label"] == "Club"


def test_day_to_items_classes_sorted_by_time_unparseable_last():
    day = _day(schedule=[
        {"time": "TBD", "title": "A", "zoom_url": None, "course_id": "1", "course_name": "A"},
        {"time": "1:00 PM", "title": "B", "zoom_url": None, "course_id": "2", "course_name": "B"},
        {"time": "9:00 AM", "title": "C", "zoom_url": None, "course_id": "3", "course_name": "C"},
    ])
    assert [i["course_id"] for i in day_to_items(day)] == ["3", "2", "1"]


def test_day_to_items_empty_day():
    assert day_to_items(_day()) == []


def test_homepage_task_linking_an_assignment_is_checked_against_canvas():
    day = {"schedule": [], "assignments": [], "tasks": [{"course_id": "11898", "course_name": "Hum", "items": [
        {"title": "W14 - i-Ready: Growth Check",
         "url": "https://orca.instructure.com/courses/11898/assignments/808927"},
        {"title": "SUBMIT : WSQ", "url": "https://orca.instructure.com/courses/11394/quizzes/322267"}]}]}
    growth, quiz = day_to_items(day)
    assert growth["content_id"] == "808927" and growth["submittable"] is True
    assert growth["id"].startswith("task:11898:") and "808927" not in growth["id"]  # id unchanged
    assert quiz["content_id"] is None and quiz["submittable"] is False
