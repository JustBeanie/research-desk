from concurrent.futures import ThreadPoolExecutor
from sqlite3 import connect

import pytest

from research_desk.store import Busy, Store


def test_concurrent_submission_and_restore(tmp_path):
    store = Store(tmp_path / "research.sqlite3", 1, 10)
    store.initialize()

    def submit():
        return store.submit("owner", "request", "sample", "openai")

    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs = set(pool.map(lambda _: submit(), range(20)))

    assert len(jobs) == 1
    job = jobs.pop()
    with pytest.raises(ValueError, match="different brief"):
        store.submit("owner", "request", "another sample", "openai")
    with pytest.raises(Busy, match="limit"):
        store.submit("owner", "other-request", "sample", "openai")
    assert store.get("other-owner", job) is None
    assert store.claim()["id"] == job
    assert store.claim() is None
    store.finish(job, result={"title": "Sample"})

    backup_path = tmp_path / "restored.sqlite3"
    with store.connection() as live, connect(backup_path) as restored:
        live.backup(restored)
    assert Store(backup_path, 1, 10).get("owner", job)["result"] == {"title": "Sample"}


def test_restart_marks_in_flight_work_interrupted(tmp_path):
    path = tmp_path / "research.sqlite3"
    store = Store(path, 5, 10)
    store.initialize()
    interrupted = store.submit("owner", "first", "sample", "openai")
    assert store.claim()["id"] == interrupted
    waiting = store.submit("owner", "second", "sample", "openai")

    restarted = Store(path, 5, 10)
    restarted.initialize()
    assert restarted.get("owner", interrupted)["status"] == "interrupted"
    assert restarted.claim()["id"] == waiting
    assert restarted.claim() is None
