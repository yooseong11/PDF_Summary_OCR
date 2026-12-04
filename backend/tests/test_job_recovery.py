"""재시작·이력 저장 실패에도 작업을 자동 재실행하거나 이전 이력을 잃지 않는다."""
from concurrent.futures import Future
import json

import pytest

from app.errors import InternalError
from app.services import jobs
from app.services.ai import FakeAI
from app.services.job_history import JobHistory


@pytest.fixture(autouse=True)
def clean_jobs(monkeypatch):
    jobs.reset()
    monkeypatch.setattr(jobs, "submit", lambda *args, **kwargs: Future())
    yield
    jobs.reset()


def test_restart_marks_pending_work_failed_without_running_it(tmp_path, monkeypatch):
    cfg = {"storage": {"data_dir": str(tmp_path)}}
    monkeypatch.setattr(jobs, "_ensure_worker", lambda: None)
    jobs.initialize(cfg, FakeAI())
    queued = jobs.create_job(1, "a.pdf", "default", "local", FakeAI(), cfg)
    upload = jobs.create_upload_job("b.pdf", FakeAI())
    jobs.reset()  # 메모리만 사라진 서버 중단을 재현
    jobs.initialize(cfg, FakeAI())
    for job_id in (queued["job_id"], upload["job_id"]):
        record = jobs.get_job(job_id)
        assert record["status"] == "failed"
        assert record["error"]["code"] == "TASK_INTERRUPTED"
        assert record["finished_at"]
    assert jobs._pending.empty()
    monkeypatch.setattr("app.db.get_document", lambda _: {"file_name": "a.pdf"})
    retried = jobs.request_summary(1, "default", "local", FakeAI(), cfg)
    assert retried["job_id"] != queued["job_id"] and retried["status"] == "queued"


def test_completed_and_extracted_work_survives_restart(tmp_path):
    cfg = {"storage": {"data_dir": str(tmp_path)}}
    jobs.initialize(cfg, FakeAI())
    extracted = jobs.create_upload_job("a.pdf", FakeAI())
    jobs.link_document(extracted["job_id"], 7, "a.pdf")
    failed = jobs.create_upload_job("bad.pdf", FakeAI())
    jobs.fail_job(failed["job_id"], {"code": "EXTRACT_FAILED", "message": "bad", "detail": "bad", "msg_id": None})
    before = jobs.get_job(failed["job_id"])
    jobs.reset()
    ai = FakeAI()
    jobs.initialize(cfg, ai)
    assert jobs.get_job(extracted["job_id"])["status"] == "extracted"
    restored = jobs.get_job(failed["job_id"])
    assert {k: v for k, v in restored.items() if k != "progress"} == {k: v for k, v in before.items() if k != "progress"}
    assert jobs._jobs[extracted["job_id"]]["ai"] is ai


def test_progress_is_not_written_for_every_generated_token(tmp_path, monkeypatch):
    jobs.initialize({"storage": {"data_dir": str(tmp_path)}}, FakeAI())
    record = jobs.create_upload_job("a.pdf", FakeAI())
    jobs.link_document(record["job_id"], 1, "a.pdf")
    before = (tmp_path / "jobs.json").read_bytes()
    for text in ("a", "b", "c"):
        jobs._progress_cb(record["job_id"] )({"step": "final", "delta": text})
    assert (tmp_path / "jobs.json").read_bytes() == before
    assert "ai" not in json.loads(before)["jobs"][0]


def test_failed_atomic_replace_preserves_previous_history(tmp_path, monkeypatch):
    history = JobHistory(tmp_path / "jobs.json")
    history.write([])
    before = history.path.read_bytes()
    def fail(*args):
        raise OSError("disk full")
    monkeypatch.setattr("app.services.job_history.os.replace", fail)
    with pytest.raises(OSError):
        history.write([{"job_id": "new"}])
    assert history.path.read_bytes() == before
    assert list(tmp_path.glob(".jobs-*.tmp")) == []


def test_initial_history_failure_does_not_start_a_job(tmp_path, monkeypatch):
    jobs.initialize({"storage": {"data_dir": str(tmp_path)}}, FakeAI())
    def fail(*args):
        raise OSError("disk full")
    monkeypatch.setattr(jobs._history, "write", fail)
    with pytest.raises(InternalError):
        jobs.create_upload_job("a.pdf", FakeAI())
    assert jobs.list_jobs()[0] == [] and jobs._pending.empty()


def test_corrupt_history_is_not_overwritten(tmp_path):
    path = tmp_path / "jobs.json"
    path.write_text("broken history")
    with pytest.raises(ValueError):
        jobs.initialize({"storage": {"data_dir": str(tmp_path)}}, FakeAI())
    assert path.read_text() == "broken history"
