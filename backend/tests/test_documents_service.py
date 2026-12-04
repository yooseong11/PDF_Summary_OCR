"""services/documents — 업로드 폴더 규칙, 미리보기 PDF 재변환, 삭제 안전장치, 업로드 작업 상태 전이."""
from __future__ import annotations

import pytest

from app import config
from app.errors import ExtractFailed, NotFound
from app.services import documents as docs
from app.services import jobs as jobstore
from app.services.ai import FakeAI


def _cfg(tmp_path):
    return {"storage": {"data_dir": str(tmp_path)}}


def test_upload_dir_is_data_dir_uploads(tmp_path):
    assert docs.upload_dir(_cfg(tmp_path)) == tmp_path / "uploads"
    assert docs.upload_dir({}) == config.resolve("data") / "uploads"          # 기본값


# ------------------------------------------------------------------ 삭제 안전장치
def test_remove_files_deletes_original_and_sidecar(tmp_path):
    up = tmp_path / "uploads"
    up.mkdir()
    (up / "a.docx").write_bytes(b"x")
    (up / "a.pdf").write_bytes(b"p")
    docs.remove_files(_cfg(tmp_path), {"stored_path": str(up / "a.docx"), "file_type": "office"})
    assert list(up.iterdir()) == []


def test_remove_files_refuses_paths_outside_upload_dir(tmp_path):
    """DB 의 경로가 업로드 폴더 밖을 가리키면(손상·조작) 손대지 않는다."""
    (tmp_path / "uploads").mkdir()
    outside = tmp_path / "keep.pdf"
    outside.write_bytes(b"important")
    docs.remove_files(_cfg(tmp_path), {"stored_path": str(outside), "file_type": "pdf"})
    assert outside.read_bytes() == b"important"


def test_remove_files_ignores_missing_files(tmp_path):
    (tmp_path / "uploads").mkdir()
    docs.remove_files(_cfg(tmp_path), {"stored_path": str(tmp_path / "uploads" / "gone.hwp"), "file_type": "hwp"})


# ------------------------------------------------------------------ 미리보기·원본
def test_ensure_preview_pdf_reconverts_missing_sidecar(tmp_path, monkeypatch):
    src = tmp_path / "r.docx"
    src.write_bytes(b"docx-bytes")
    calls = []
    monkeypatch.setattr(docs.office, "to_pdf", lambda data, suffix, cfg: calls.append((data, suffix)) or (b"%PDF-new", {}))
    doc = {"stored_path": str(src), "file_type": "office"}
    pdf = docs.ensure_preview_pdf(doc, {})
    assert pdf == tmp_path / "r.pdf" and pdf.read_bytes() == b"%PDF-new" and calls == [(b"docx-bytes", ".docx")]
    docs.ensure_preview_pdf(doc, {})                                         # 이미 있으면 다시 변환하지 않음
    assert len(calls) == 1


def test_ensure_preview_pdf_uses_hwp_converter_for_hwp(tmp_path, monkeypatch):
    src = tmp_path / "r.hwp"
    src.write_bytes(b"hwp")
    monkeypatch.setattr(docs.hwp, "to_pdf", lambda data, suffix, cfg: (b"%PDF-hwp", {}))
    monkeypatch.setattr(docs.office, "to_pdf", lambda *a: pytest.fail("office 변환기를 쓰면 안 됨"))
    assert docs.ensure_preview_pdf({"stored_path": str(src), "file_type": "hwp"}, {}).read_bytes() == b"%PDF-hwp"


def test_ensure_preview_pdf_without_original_is_not_found(tmp_path):
    with pytest.raises(NotFound):
        docs.ensure_preview_pdf({"stored_path": str(tmp_path / "gone.docx"), "file_type": "office"}, {})


def test_original_file_missing_is_not_found(tmp_path):
    with pytest.raises(NotFound):
        docs.original_file({"stored_path": str(tmp_path / "gone.pdf")})


# ------------------------------------------------------------------ 업로드 작업 상태 전이
def test_run_upload_success_links_document_to_job(client, digital_pdf):
    jobstore.reset()
    job = jobstore.create_upload_job("r.pdf", ai=None)
    res = docs.run_upload(job["job_id"], config.get(), digital_pdf, "r.pdf", "pdf", FakeAI(), None)
    assert set(res) == {"document_id", "file_name", "page_count", "ocr_used", "ocr_pages", "extract_s"}
    got = jobstore.get_job(job["job_id"])
    assert got["document_id"] == res["document_id"] and got["status"] not in ("failed", "uploading")


def test_run_upload_failure_marks_job_failed_and_reraises(tmp_path, monkeypatch):
    jobstore.reset()
    job = jobstore.create_upload_job("bad.pdf", ai=None)

    def boom(*a, **k):
        raise ExtractFailed("읽을 수 없음")
    monkeypatch.setattr(docs.extract, "extract", boom)
    with pytest.raises(ExtractFailed):
        docs.run_upload(job["job_id"], _cfg(tmp_path), b"x", "bad.pdf", "pdf", FakeAI(), None)
    got = jobstore.get_job(job["job_id"])
    assert got["status"] == "failed" and got["error"]["code"] == "EXTRACT_FAILED"


def test_run_upload_unexpected_error_marks_job_internal(tmp_path, monkeypatch):
    jobstore.reset()
    job = jobstore.create_upload_job("bad.pdf", ai=None)
    monkeypatch.setattr(docs.extract, "extract", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("뜻밖")))
    with pytest.raises(RuntimeError):
        docs.run_upload(job["job_id"], _cfg(tmp_path), b"x", "bad.pdf", "pdf", FakeAI(), None)
    got = jobstore.get_job(job["job_id"])
    assert got["status"] == "failed" and got["error"]["code"] == "INTERNAL"


def test_run_upload_records_progress_for_pill(tmp_path, monkeypatch):
    """추출 진행 알림이 작업 레지스트리(알약)에도 기록되고, 콜백(스트리밍)에도 전달된다."""
    jobstore.reset()
    job = jobstore.create_upload_job("r.pdf", ai=None)
    seen = []

    def fake_extract(data, kind, ai, cfg, image_ocr=None, on_progress=None):
        on_progress({"page": 1, "pages": 2, "step": "text"})
        raise ExtractFailed("중단")                                           # 저장 전에 멈춰도 진행은 이미 기록됨
    monkeypatch.setattr(docs.extract, "extract", fake_extract)
    with pytest.raises(ExtractFailed):
        docs.run_upload(job["job_id"], _cfg(tmp_path), b"x", "r.pdf", "pdf", FakeAI(), None, progress=seen.append)
    assert seen == [{"page": 1, "pages": 2, "step": "text"}]
    assert jobstore.get_job(job["job_id"])["status"] == "failed"              # 실패 표시가 진행 기록을 덮어씀
    jobstore.reset()
