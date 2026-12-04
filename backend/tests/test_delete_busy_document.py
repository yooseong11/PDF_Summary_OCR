from concurrent.futures import Future
import threading

import pytest

from app.errors import DocumentBusy, NotFound
from app.services import documents, jobs


@pytest.fixture(autouse=True)
def clean_jobs(monkeypatch):
    jobs.reset()
    monkeypatch.setattr(jobs, "submit", lambda *args, **kwargs: Future())
    yield
    jobs.reset()


@pytest.mark.parametrize("status", ["queued", "running"])
def test_delete_rejects_any_mode_while_summary_is_active(monkeypatch, status):
    monkeypatch.setattr(jobs, "_ensure_worker", lambda: None)
    record = jobs.create_job(1, "a.pdf", "sections", "local", None, {})
    jobs._set(record["job_id"], status=status)
    monkeypatch.setattr(documents.db, "delete_result", lambda *args: pytest.fail("DB 삭제에 도달하면 안 됨"))
    with pytest.raises(DocumentBusy):
        documents.delete_result(1, "default", {})


def test_indexing_is_protected_without_a_summary_job(monkeypatch):
    monkeypatch.setattr(documents.db, "delete_result", lambda *args: pytest.fail("DB 삭제에 도달하면 안 됨"))
    with jobs.using_document(1), pytest.raises(DocumentBusy):
        documents.delete_result(1, None, {})


@pytest.mark.parametrize("status", ["done", "failed", "extracted"])
def test_finished_and_extracted_jobs_do_not_block_deletion(monkeypatch, status):
    record = jobs.create_upload_job("a.pdf", None)
    jobs.link_document(record["job_id"], 1, "a.pdf")
    jobs._set(record["job_id"], status=status)
    deleted = []
    monkeypatch.setattr(documents.db, "delete_result", lambda *args: deleted.append(args))
    assert documents.delete_result(1, None, {}) is None
    assert deleted == [(1, None)]


def test_summary_registration_cannot_pass_document_deletion(monkeypatch):
    entered, release, registering = threading.Event(), threading.Event(), threading.Event()
    exists = [True]
    errors = []
    def delete(*args):
        entered.set()
        assert release.wait(3)
        exists[0] = False
    monkeypatch.setattr(documents.db, "delete_result", delete)
    monkeypatch.setattr(documents.db, "get_document", lambda _: {"file_name": "a.pdf"} if exists[0] else None)
    def register():
        registering.set()
        try:
            jobs.request_summary(1, "default", "local", None, {})
        except Exception as exc:
            errors.append(exc)
    deletion = threading.Thread(target=lambda: documents.delete_result(1, None, {}))
    registration = threading.Thread(target=register)
    deletion.start()
    assert entered.wait(3)
    registration.start()
    assert registering.wait(3)
    release.set()
    deletion.join(3)
    registration.join(3)
    assert not deletion.is_alive() and not registration.is_alive()
    assert len(errors) == 1 and isinstance(errors[0], NotFound)
    assert jobs.list_jobs()[0] == []
