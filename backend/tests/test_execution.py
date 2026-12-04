"""멈춘 계산·연결 종료가 실제 자식 종료와 다음 작업 실행으로 이어지는지 검증."""
from concurrent.futures import Future
import threading
import time

import pytest

from app.errors import TaskCancelled, TaskTimeout, TooManyPages
from app.services import execution, jobs
from app.services.ai import FakeAI


class StuckAI(FakeAI):
    def embed(self, texts):
        time.sleep(60)
        return super().embed(texts)


class BadAI(FakeAI):
    def embed(self, texts):
        raise TooManyPages(20, 10)


def test_timeout_stops_computation_and_next_task_runs():
    with execution.scope(execution.Control(0.4)):
        with pytest.raises(TaskTimeout):
            execution.compute("embed", {}, StuckAI(), (["text"],), None)
    with execution.scope(execution.Control(10)):
        vectors, model = execution.compute("embed", {}, FakeAI(), (["text"],), None)
    assert len(vectors) == 1 and model


def test_cancellation_stops_a_running_computation():
    control = execution.Control(30)
    timer = threading.Timer(0.4, control.cancelled.set)
    timer.start()
    try:
        with execution.scope(control), pytest.raises(TaskCancelled):
            execution.compute("embed", {}, StuckAI(), (["text"],), None)
    finally:
        timer.cancel()


def test_child_app_error_preserves_code_message_and_status():
    with execution.scope(execution.Control(10)), pytest.raises(Exception) as caught:
        execution.compute("embed", {}, BadAI(), (["text"],), None)
    assert caught.value.code == "TOO_MANY_PAGES"
    assert caught.value.status == 413
    assert "20" in caught.value.message


def test_same_document_simultaneous_requests_create_one_job(monkeypatch):
    jobs.reset()
    monkeypatch.setattr("app.db.get_document", lambda _: {"file_name": "a.pdf"})
    monkeypatch.setattr(jobs, "submit", lambda *args, **kwargs: Future())
    results = []
    threads = [threading.Thread(target=lambda: results.append(jobs.request_summary(1, "default", "local", None, {})))
               for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len({r["job_id"] for r in results}) == 1
    assert len(jobs.list_jobs()[0]) == 1
    jobs.reset()
