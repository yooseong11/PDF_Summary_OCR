import asyncio
import json
import threading

import pytest
from fastapi.testclient import TestClient

from app import config, db
from app.errors import TaskCancelled
from app.main import create_app
from app.routers.documents import _request_work, _stream_events
from app.schemas import UploadResponse
from app.services import execution, jobs
from app.services.ai import FakeAI


def test_closing_stream_signals_worker_cancellation():
    stopped = threading.Event()
    def work(emit):
        control = execution.current()
        emit({"step": "text"})
        if control.cancelled.wait(3):
            stopped.set()
        return UploadResponse(document_id=1, file_name="a.pdf", page_count=1,
                              ocr_used=False, ocr_pages=[], extract_s=0)
    async def run():
        stream = _stream_events("test", work, {})
        assert "text" in await anext(stream)
        await stream.aclose()
    asyncio.run(run())
    assert stopped.wait(3)


def test_nonstream_disconnect_signals_running_work():
    started, stopped = threading.Event(), threading.Event()
    def work():
        started.set()
        control = execution.current()
        if control.cancelled.wait(3):
            stopped.set()
        control.check()
    class Request:
        async def is_disconnected(self):
            return started.is_set()
    async def run():
        with pytest.raises(TaskCancelled):
            await _request_work(Request(), work, {})
    asyncio.run(run())
    assert stopped.wait(3)


@pytest.mark.parametrize("stream", [False, True])
def test_summary_http_request_uses_isolated_pipeline_and_saves(tmp_path, monkeypatch, stream):
    jobs.reset()
    saved = []
    monkeypatch.setattr(db, "init", lambda _: None)
    monkeypatch.setattr(db, "close", lambda: None)
    monkeypatch.setattr(db, "upload_paths", lambda: [])
    monkeypatch.setattr(db, "recover_pending_indexes", lambda: None)
    monkeypatch.setattr(db, "get_document", lambda _: {"id": 1, "file_name": "a.pdf"})
    monkeypatch.setattr(db, "get_pages", lambda _: [{"page_no": 1, "text": "문서 요약과 검색을 검증하는 보고서입니다."}])
    monkeypatch.setattr(db, "save_summary", lambda *args: saved.append(args))
    monkeypatch.setattr(db, "set_index_status", lambda *args: None)
    monkeypatch.setattr(db, "save_chunks", lambda *args: None)
    cfg = config.with_patch({"storage": {"data_dir": str(tmp_path), "log_dir": str(tmp_path / "logs")},
                             "server": {"https": False}, "ai": {"mode": "fake"}})
    try:
        with TestClient(create_app(cfg, FakeAI())) as client:
            response = client.post("/api/documents/1/summary", params={"stream": int(stream)}, json={})
            assert response.status_code == 200, response.text
            result = json.loads(response.text.splitlines()[-1])["result"] if stream else response.json()
            assert result["document_id"] == 1 and result["summary"]["overview"]
            assert len(saved) == 1
            if stream:
                frames = [json.loads(line) for line in response.text.splitlines()]
                draft = "".join(frame.get("delta", "") for frame in frames[:-1])
                assert json.loads(draft)["overview"]
    finally:
        jobs.reset()
