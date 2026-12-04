"""요약 파이프라인(services/pipeline.run_summary) — 동기 요약(IF-02)과 작업 큐가 같은 코드를 쓰는지."""
from __future__ import annotations

import time

import pytest

from app import config, db
from app.services import pipeline
from app.services.ai import FakeAI
from conftest import upload

RESULT_KEYS = {"document_id", "summary", "keywords", "llm", "llm_model", "elapsed_s"}


def _wait_done(client, job_id, timeout=30):
    for _ in range(int(timeout * 2)):
        j = client.get(f"/api/jobs/{job_id}").json()
        if j["status"] in ("done", "failed"):
            return j
        time.sleep(0.5)
    raise AssertionError(f"job {job_id} not finished")


def test_run_summary_saves_summary_and_returns_result(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    events: list[dict] = []
    res = pipeline.run_summary(doc, "local", "default", FakeAI(), config.get(), on_progress=events.append)
    assert set(res) == RESULT_KEYS and res["document_id"] == doc and res["llm"] == "local"
    assert res["summary"]["overview"] and res["keywords"]
    saved = db.get_summary(doc, "default")                       # 요약이 저장됨
    assert saved["overview"] == res["summary"]["overview"] and saved["llm"] == "local"
    assert any(e.get("step") == "final" for e in events)         # 진행 알림이 호출자에게 전달됨


def test_run_summary_indexes_even_when_nothing_else_asked(client, digital_pdf):
    """요약 직후 색인이 끝나 있다 (같은 점유 안에서 — 다음 파일과 겹치지 않게)."""
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    pipeline.run_summary(doc, "local", "default", FakeAI(), config.get())
    item = next(i for i in client.get("/api/documents").json()["items"] if i["document_id"] == doc)
    assert item["index_status"] == "ok"


def test_run_summary_unknown_document_fails_not_silently(client):
    with pytest.raises(Exception):
        pipeline.run_summary(987654, "local", "default", FakeAI(), config.get())


def test_sync_summary_and_job_use_same_pipeline(client, digital_pdf):
    """같은 문서·같은 가짜 AI → 동기 응답과 작업 결과가 같은 내용 (두 군데에 복사돼 있던 순서를 하나로 합친 뒤)."""
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    sync = client.post(f"/api/documents/{doc}/summary", json={}).json()
    job = _wait_done(client, client.post("/api/jobs", json={"document_id": doc}).json()["job_id"])
    assert job["status"] == "done", job
    assert set(job["result"]) == RESULT_KEYS
    assert job["result"]["summary"]["overview"] == sync["summary"]["overview"]
    assert [k["word"] for k in job["result"]["keywords"]] == [k["word"] for k in sync["keywords"]]
    assert job["result"]["llm_model"] == sync["llm_model"]


def test_job_failure_still_reported_after_unification(client, digital_pdf, monkeypatch):
    """파이프라인이 예외를 내면 작업은 failed + 공용 오류 형식 (2단계에서 맞춘 INTERNAL)."""
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]

    def boom(*a, **k):
        raise RuntimeError("요약 중 문제")
    monkeypatch.setattr(pipeline, "run_summary", boom)
    job = _wait_done(client, client.post("/api/jobs", json={"document_id": doc}).json()["job_id"])
    assert job["status"] == "failed"
    assert job["error"]["code"] == "INTERNAL" and "요약 중 문제" in job["error"]["detail"]
