"""실제 PostgreSQL과 앱 수명 주기로 중단 복구·수동 재시도·삭제 거부를 검증한다."""
import time

from app import db
from app.services import jobs


def test_restart_preserves_summary_marks_job_and_index_failed_then_allows_retry(make_client, tmp_path):
    pages = [{"page_no": 1, "text": "서버 중단 이후 문서 요약과 검색 색인 복구를 검증합니다.", "source": "text_layer"}]
    with make_client() as client:
        doc_id = db.create_document("a.pdf", tmp_path / "a.pdf", 20, "pdf", pages, None, 0.1)
        db.save_summary(doc_id, {"overview": "기존 요약", "key_points": [], "conclusion": "기존 결론", "mode": "default"},
                        [], "local", "old-model", 0.1)
        db.set_index_status(doc_id, "pending")
        record = jobs.create_upload_job("a.pdf", client.app.state.ai)
        jobs.link_document(record["job_id"], doc_id, "a.pdf")
        jobs._set(record["job_id"], status="running")
    with make_client() as client:
        restored = client.get(f"/api/jobs/{record['job_id']}").json()
        assert restored["status"] == "failed" and restored["error"]["code"] == "TASK_INTERRUPTED"
        assert db.get_summary(doc_id)["overview"] == "기존 요약"
        assert db.get_document(doc_id)["index_status"] == "failed"
        assert jobs._pending.empty()
        retry = client.post("/api/jobs", json={"document_id": doc_id}).json()
        assert retry["job_id"] != record["job_id"]
        for _ in range(100):
            result = client.get(f"/api/jobs/{retry['job_id']}").json()
            if result["status"] in ("done", "failed"):
                break
            time.sleep(0.1)
        assert result["status"] == "done", result
        assert db.get_summary(doc_id)["llm_model"] != "old-model"


def test_delete_http_rejects_active_job_and_succeeds_after_failure(make_client, tmp_path):
    with make_client() as client:
        doc_id = db.create_document("a.pdf", tmp_path / "a.pdf", 20, "pdf",
                                    [{"page_no": 1, "text": "원문", "source": "text_layer"}], None, 0.1)
        record = jobs.create_upload_job("a.pdf", client.app.state.ai)
        jobs.link_document(record["job_id"], doc_id, "a.pdf")
        jobs._set(record["job_id"], status="queued")
        response = client.delete(f"/api/documents/{doc_id}")
        assert response.status_code == 409 and response.json()["error"]["code"] == "DOCUMENT_BUSY"
        assert db.get_document(doc_id)
        jobs.fail_job(record["job_id"], {"code": "TASK_INTERRUPTED", "message": "중단", "msg_id": None, "detail": ""})
        assert client.delete(f"/api/documents/{doc_id}").status_code == 200
        assert db.get_document(doc_id) is None
