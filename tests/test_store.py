import json
import os

import store

D = "2026-12-02"


def test_draft_roundtrip(tmp_path):
    draft = {"items": [{"id": "a"}], "error": None, "built_at": "x"}
    store.save_draft(str(tmp_path), D, draft)
    assert store.load_draft(str(tmp_path), D) == draft


def test_publish_roundtrip_records_by(tmp_path):
    store.publish(str(tmp_path), D, [{"id": "a"}], by="parent")
    pub = store.load_published(str(tmp_path), D)
    assert pub["items"] == [{"id": "a"}]
    assert pub["by"] == "parent"
    assert pub["published_at"]


def test_checks_set_and_unset(tmp_path):
    d = str(tmp_path)
    store.set_check(d, D, "a", True)
    store.set_check(d, D, "b", True)
    store.set_check(d, D, "a", False)
    assert store.load_checks(d, D) == {"b"}


def test_log_miss_appends_jsonl(tmp_path):
    d = str(tmp_path)
    store.log_miss(d, {"type": "missing", "label": "x"})
    store.log_miss(d, {"type": "extra", "label": "y"})
    lines = open(os.path.join(d, "misses.jsonl")).read().splitlines()
    assert len(lines) == 2
    assert all("logged_at" in json.loads(line) for line in lines)
    assert json.loads(lines[1])["type"] == "extra"


def test_sent_roundtrip(tmp_path):
    d = str(tmp_path)
    store.mark_sent(d, D, "draft_ready")
    assert store.load_sent(d, D) == {"draft_ready"}


def test_missing_files_return_defaults(tmp_path):
    d = str(tmp_path)
    assert store.load_draft(d, D) is None
    assert store.load_published(d, D) is None
    assert store.load_checks(d, D) == set()
    assert store.load_sent(d, D) == set()
    assert store.load_settings(d) == {"student_name": "", "pet_name": ""}


def test_corrupt_json_returns_default(tmp_path):
    d = str(tmp_path)
    os.makedirs(os.path.join(d, "checks"))
    with open(os.path.join(d, "checks", f"{D}.json"), "w") as f:
        f.write("{")
    assert store.load_checks(d, D) == set()


def test_settings_merge_with_defaults(tmp_path):
    d = str(tmp_path)
    with open(os.path.join(d, "settings.json"), "w") as f:
        json.dump({"student_name": "Sam"}, f)
    assert store.load_settings(d) == {"student_name": "Sam", "pet_name": ""}


def test_data_dir_reads_env_at_call_time(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert store.data_dir() == str(tmp_path)


def test_dated_paths_refuse_non_dates(tmp_path):
    import pytest
    with pytest.raises(ValueError):
        store.save_draft(str(tmp_path), "../escaped", {"items": []})
    assert not (tmp_path.parent / "escaped.json").exists()


def test_set_check_concurrent_taps_not_lost(tmp_path):
    import threading
    d = str(tmp_path)
    ids = [f"i{n}" for n in range(40)]
    threads = [threading.Thread(target=store.set_check, args=(d, D, i, True)) for i in ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert store.load_checks(d, D) == set(ids)
