"""작업 큐 관리: 워커 재시작·생존, 끝난 작업 정리, 진행 기록 원자성, 차례 판정 공통화 (DB 없이 돈다)."""
from __future__ import annotations

import queue
import threading
import time

import pytest

from app.errors import ExtractFailed
from app.services import jobs as jobstore


@pytest.fixture(autouse=True)
def _clean():
    jobstore.reset()
    yield
    jobstore.reset()


def _put(job_id, status, created_at=1.0, **extra):
    rec = {"job_id": job_id, "document_id": 1, "file_name": "a.pdf", "mode": "default", "llm": "local",
           "status": status, "progress": None, "result": None, "error": None, "created_at": created_at,
           "started_at": None, "finished_at": None, "ai": None, **extra}
    with jobstore._job_lock:
        jobstore._jobs[job_id] = rec


# ------------------------------------------------------------------ 워커
def test_ensure_worker_restarts_dead_thread(monkeypatch):
    """워커 스레드가 죽어 있으면 다음 작업 생성 때 새로 뜬다 (예전엔 _worker_started 가 True 로 남아 영영 안 뜸)."""
    started = threading.Event()
    monkeypatch.setattr(jobstore, "_worker_loop", started.set)               # 바로 끝나는 가짜 워커
    dead = threading.Thread(target=lambda: None)
    dead.start()
    dead.join()
    monkeypatch.setattr(jobstore, "_worker", dead)
    jobstore._ensure_worker()
    assert started.wait(2) and jobstore._worker is not dead


def test_ensure_worker_keeps_live_thread(monkeypatch):
    stop = threading.Event()
    live = threading.Thread(target=stop.wait, daemon=True)
    live.start()
    monkeypatch.setattr(jobstore, "_worker", live)
    monkeypatch.setattr(jobstore, "_worker_loop", lambda: pytest.fail("살아 있는 워커가 있는데 새로 띄움"))
    jobstore._ensure_worker()
    assert jobstore._worker is live
    stop.set()


def test_unexpected_error_fails_only_that_job_and_worker_keeps_running(monkeypatch):
    """_run_job 밖(차례 대기 등)에서 예외가 나도 워커는 살아남아 다음 작업을 처리한다."""
    _put("bad", "queued")
    _put("good", "queued", created_at=2.0)
    calls = []

    def fake_run(job_id):
        calls.append(job_id)
        if job_id == "bad":
            raise RuntimeError("차례 판정 중 오류")
        jobstore._set(job_id, status="done", finished_at=time.time())
    monkeypatch.setattr(jobstore, "_run_job", fake_run)
    q = queue.Queue()                                   # 앞선 테스트가 띄운 실제 워커는 옛 큐에서 기다리므로 이 큐를 못 본다
    monkeypatch.setattr(jobstore, "_pending", q)
    q.put("bad")
    q.put("good")
    t = threading.Thread(target=jobstore._worker_loop, daemon=True)
    t.start()
    for _ in range(100):
        if jobstore.get_job("good")["status"] == "done":
            break
        time.sleep(0.05)
    assert calls == ["bad", "good"] and t.is_alive()    # bad 가 예외를 내도 워커는 good 까지 처리하고 살아 있다
    bad = jobstore.get_job("bad")
    assert bad["status"] == "failed" and bad["error"]["code"] == "INTERNAL" and "차례 판정" in bad["error"]["detail"]


def test_pipeline_failure_is_reported_with_app_error_payload(monkeypatch):
    _put("j", "queued", llm="local", document_id=5)

    def boom(*a, **k):
        raise ExtractFailed("원문 없음")
    monkeypatch.setattr(jobstore.pipeline, "run_summary", boom)
    monkeypatch.setattr(jobstore, "wait_summary_turn", lambda job_id: None)
    jobstore._run_job("j")
    j = jobstore.get_job("j")
    assert j["status"] == "failed" and j["error"]["code"] == "EXTRACT_FAILED" and j["finished_at"]


# ------------------------------------------------------------------ 끝난 작업 정리
def test_finished_jobs_are_evicted_oldest_first(monkeypatch):
    monkeypatch.setattr(jobstore, "KEEP_FINISHED", 3)
    for i in range(6):
        _put(f"f{i}", "queued", created_at=float(i))
        jobstore._set(f"f{i}", status="done" if i % 2 else "failed", finished_at=100.0 + i)
    kept = {j["job_id"] for j in jobstore.list_jobs(limit_recent=50)[0]}
    assert kept == {"f3", "f4", "f5"}                                         # 가장 최근에 끝난 3건만
    assert jobstore.get_job("f0") is None


def test_eviction_never_touches_unfinished_jobs(monkeypatch):
    monkeypatch.setattr(jobstore, "KEEP_FINISHED", 1)
    _put("run", "running", created_at=1.0)
    _put("wait", "extracted", created_at=2.0)
    _put("q", "queued", created_at=3.0)
    for i in range(4):
        _put(f"d{i}", "queued", created_at=10.0 + i)
        jobstore._set(f"d{i}", status="done", finished_at=50.0 + i)
    assert {"run", "wait", "q"} <= {j["job_id"] for j in jobstore.list_jobs()[0]}
    assert jobstore.get_job("d3") is not None and jobstore.get_job("d0") is None


def test_failed_upload_also_counts_as_finished(monkeypatch):
    monkeypatch.setattr(jobstore, "KEEP_FINISHED", 2)
    for i in range(4):
        _put(f"u{i}", "uploading", created_at=float(i))
        jobstore.fail_job(f"u{i}", {"code": "EXTRACT_FAILED"})
        time.sleep(0.002)                                                     # finished_at 순서를 구분
    assert jobstore.get_job("u0") is None and jobstore.get_job("u3") is not None


# ------------------------------------------------------------------ 진행 기록
def test_progress_cb_accumulates_draft_and_resets_on_new_attempt():
    _put("j", "running")
    cb = jobstore._progress_cb("j")
    cb({"step": "final", "delta": "abc"})
    cb({"step": "final", "delta": "def"})
    assert jobstore.get_job("j")["progress"]["draft"] == "abcdef"
    cb({"step": "final"})                                                     # delta 없는 final = 새 시도 시작
    assert jobstore.get_job("j")["progress"]["draft"] == ""
    cb({"step": "note", "page": 2, "pages": 5, "title": "t"})
    p = jobstore.get_job("j")["progress"]
    assert (p["step"], p["page"], p["pages"], p["title"]) == ("note", 2, 5, "t") and "draft" not in p


def test_progress_cb_caps_draft_and_ignores_missing_job():
    _put("j", "running")
    cb = jobstore._progress_cb("j")
    cb({"step": "final", "delta": "x" * (jobstore.DRAFT_MAX + 500)})
    assert len(jobstore.get_job("j")["progress"]["draft"]) == jobstore.DRAFT_MAX
    jobstore._progress_cb("없는작업")({"step": "final", "delta": "a"})          # 지워진 작업이면 조용히 무시


def test_progress_cb_concurrent_deltas_are_not_lost():
    """여러 스레드가 동시에 delta 를 붙여도 글자가 사라지지 않는다 (읽기·쓰기를 한 락 안에서)."""
    _put("j", "running")
    cb = jobstore._progress_cb("j")
    cb({"step": "final"})

    def push():
        for _ in range(200):
            cb({"step": "final", "delta": "a"})
    ts = [threading.Thread(target=push) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(jobstore.get_job("j")["progress"]["draft"]) == 800


# ------------------------------------------------------------------ 차례 판정 (공통화 뒤에도 같은 규칙)
def test_claim_returns_true_for_missing_job():
    assert jobstore.claim_extract_turn("없음") is True and jobstore.claim_summary_turn("없음") is True


def test_claim_extract_promotes_waiting_to_uploading_but_summary_claim_does_not_change_status():
    _put("e", "waiting", created_at=1.0)
    assert jobstore.claim_extract_turn("e") is True
    assert jobstore.get_job("e")["status"] == "uploading" and jobstore.get_job("e")["progress"] == {"stage": "uploading"}
    _put("s", "queued", created_at=0.5)
    jobstore._set("e", status="done", finished_at=2.0)
    assert jobstore.claim_summary_turn("s") is True and jobstore.get_job("s")["status"] == "queued"


def test_claim_respects_wrong_status():
    _put("x", "extracted")
    assert jobstore.claim_extract_turn("x") is False and jobstore.claim_summary_turn("x") is False


def test_active_for_document_filters_by_mode_and_returns_earliest():
    _put("a", "running", created_at=2.0, mode="sections")
    _put("b", "queued", created_at=1.0, mode="default")
    _put("c", "done", created_at=0.5, mode="default")
    assert jobstore.active_for_document(1)["job_id"] == "b"                   # 가장 먼저 만든 진행중
    assert jobstore.active_for_document(1, "sections")["job_id"] == "a"
    assert jobstore.find_active(1, "default")["job_id"] == "b"
    assert jobstore.find_active(1, "nope") is None and jobstore.active_for_document(99) is None


def test_removed_names_are_gone():
    for name in ("_rev", "_bump", "revision", "_worker_started"):
        assert not hasattr(jobstore, name), f"jobs.{name} 는 쓰이지 않아 지웠다"
