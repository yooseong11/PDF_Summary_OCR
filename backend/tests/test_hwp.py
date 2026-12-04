"""HWP/HWPX 업로드 연결 테스트 (검증·변환 배관).

- validate/to_pdf/extract 테스트는 DB 없이 돈다.
- API 업로드 테스트는 make_client 를 쓰므로 DB 없으면 자동 스킵 (conftest).
- 실제 rhwp 바이너리가 없어도 스텁으로 돈다. 실바이너리 검증은 scripts/hwp_cli.py 로 수동.
"""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import psycopg
import pymupdf
import pytest

from app import config, db
from app.errors import ExtractFailed, InvalidFileType
from app.services import extract
from app.services.ai import FakeAI
from app.services.extract.inputs.hwp import to_pdf
from conftest import upload

OLE = bytes.fromhex("D0CF11E0A1B11AE1")      # HWP 5.0 = OLE 복합 문서 (실샘플 확인)
# 영문으로 둔다: pymupdf 기본 폰트(helvetica)는 한글을 넣지 못한다
STUB_TEXT = "stub converted text layer passes the twenty chars rule easily"


def _hwpx_bytes(with_marker=True):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/content.hpf" if with_marker else "doc.txt", "<root/>")
    return buf.getvalue()


def _cfg(**kw):
    base = {"upload": {"allowed_exts": [".pdf", ".png", ".hwp", ".hwpx"], "max_mb": 20}}
    base.update(kw)
    return base


def _stub_pdf_bytes():
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), STUB_TEXT)
    return doc.tobytes()


def _stub_bin(tmp_path, monkeypatch, fail=False):
    """가짜 rhwp: -o 경로에 미리 만든 PDF 복사 + 매니페스트 출력 (FAIL=1 이면 exit 1)."""
    pdf = tmp_path / "stub.pdf"
    pdf.write_bytes(_stub_pdf_bytes())
    sh = tmp_path / "rhwp"
    sh.write_text('#!/bin/sh\nif [ "$STUB_FAIL" = "1" ]; then echo "stub boom" >&2; exit 1; fi\n'
                  'out=""; prev=""; for a in "$@"; do if [ "$prev" = "-o" ]; then out="$a"; fi; prev="$a"; done\n'
                  'cp "$STUB_PDF" "$out"\n'
                  'echo \'{"schemaVersion":"1.0","pageCount":1,"renderedCount":1}\'\n')
    sh.chmod(0o755)
    monkeypatch.setenv("STUB_PDF", str(pdf))
    monkeypatch.setenv("STUB_FAIL", "1" if fail else "0")
    return str(sh)


# ---------------------------------------------------------------- 검증
def test_validate_hwp_kind():
    assert extract.validate(OLE + bytes(100), "보고서.hwp", _cfg()) == "hwp"


def test_validate_hwpx_kind():
    assert extract.validate(_hwpx_bytes(), "보고서.hwpx", _cfg()) == "hwp"


def test_validate_hwp_bad_signature():
    with pytest.raises(InvalidFileType):
        extract.validate(b"\x89PNG\r\n\x1a\n" + bytes(100), "가짜.hwp", _cfg())


def test_validate_hwpx_without_marker():
    with pytest.raises(InvalidFileType):
        extract.validate(_hwpx_bytes(with_marker=False), "가짜.hwpx", _cfg())


def test_validate_still_rejects_other_exts():
    with pytest.raises(InvalidFileType):
        extract.validate(b"xxx", "문서.doc", _cfg())


# ---------------------------------------------------------------- 변환 배관
def test_to_pdf_stub_success(tmp_path, monkeypatch):
    pdf, manifest = to_pdf(b"fake-hwp-bytes", ".hwp", {"hwp": {"bin": _stub_bin(tmp_path, monkeypatch)}})
    assert pdf.startswith(b"%PDF-") and manifest["renderedCount"] == 1


def test_to_pdf_stub_failure(tmp_path, monkeypatch):
    with pytest.raises(ExtractFailed):
        to_pdf(b"fake-hwp-bytes", ".hwp", {"hwp": {"bin": _stub_bin(tmp_path, monkeypatch, fail=True)}})


def test_to_pdf_no_binary(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BACKEND_DIR", tmp_path)
    monkeypatch.delenv("RHWP_BIN", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(ExtractFailed):
        to_pdf(b"fake-hwp-bytes", ".hwp", {"hwp": {"bin": str(tmp_path / "없음")}})


def test_extract_hwpx_uses_converted_text_layer(tmp_path, monkeypatch):
    pages, ocr_model, _, converted = extract.extract(_hwpx_bytes(), "hwp", FakeAI(),
                                          {"hwp": {"bin": _stub_bin(tmp_path, monkeypatch)}})
    assert STUB_TEXT in pages[0]["text"] and pages[0]["source"] == "text_layer" and ocr_model is None
    assert converted is not None and converted.startswith(b"%PDF-")   # 미리보기용 변환본


# ---------------------------------------------------------------- API (DB 필요)
def test_upload_hwpx_saves_hwp_kind(make_client, tmp_path, monkeypatch):
    stub = _stub_bin(tmp_path, monkeypatch)
    with make_client(patch={"hwp": {"bin": stub}}) as c:
        r = upload(c, _hwpx_bytes(), "보고서.hwpx")
        assert r.status_code == 200, r.text
        detail = c.get(f"/api/documents/{r.json()['document_id']}").json()
        assert detail["file_type"] == "hwp" and STUB_TEXT in detail["text"]


def test_upload_hwp_saves_converted_pdf_sidecar_and_serves_it(make_client, tmp_path, monkeypatch):
    """변환 PDF 를 원본 옆 <uuid>.pdf 로 저장, /file 은 그 PDF 를 '<원본 이름>.pdf' 로 돌려준다."""
    stub = _stub_bin(tmp_path, monkeypatch)
    with make_client(patch={"hwp": {"bin": stub}}) as c:
        doc = upload(c, OLE + bytes(100), "회의록.hwp").json()["document_id"]
        stored = db.get_document(doc)["stored_path"]
        assert stored.endswith(".hwp") and Path(stored).with_suffix(".pdf").read_bytes().startswith(b"%PDF-")
        r = c.get(f"/api/documents/{doc}/file")
        assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
        assert r.content.startswith(b"%PDF-") and "%ED%9A%8C%EC%9D%98%EB%A1%9D.pdf" in r.headers["content-disposition"]
        Path(stored).with_suffix(".pdf").unlink()                   # 사이드카가 없어져도 다시 만든다
        assert c.get(f"/api/documents/{doc}/file").content.startswith(b"%PDF-")
        assert Path(stored).with_suffix(".pdf").exists()


def test_hwp_summary_and_download(make_client, tmp_path, monkeypatch):
    stub = _stub_bin(tmp_path, monkeypatch)
    with make_client(patch={"hwp": {"bin": stub}}) as c:
        doc = upload(c, _hwpx_bytes(), "보고서.hwpx").json()["document_id"]
        assert c.post(f"/api/documents/{doc}/summary", json={}).status_code == 200
        d = c.get(f"/api/documents/{doc}/download", params={"format": "txt"})
        assert d.status_code == 200 and "_summary.txt" in d.headers["content-disposition"]


def test_config_reports_hwp_converter(make_client, tmp_path, monkeypatch):
    with make_client(patch={"hwp": {"bin": _stub_bin(tmp_path, monkeypatch)}}) as c:
        assert c.get("/api/config").json()["hwp"]["available"] is True
    monkeypatch.setattr(config, "BACKEND_DIR", tmp_path / "none")
    monkeypatch.delenv("RHWP_BIN", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "none"))
    with make_client(patch={"hwp": {"bin": ""}}) as c:
        h = c.get("/api/config").json()["hwp"]
        assert h["available"] is False and "rhwp" in h["detail"]


def test_existing_db_constraint_is_upgraded(make_client):
    """v0.08 이전에 만든 DB(file_type CHECK 에 hwp 없음)도 백엔드 시작 시 자동으로 바뀐다."""
    from conftest import TEST_DB
    with make_client():
        pass
    with psycopg.connect(TEST_DB, autocommit=True) as c:
        c.execute("ALTER TABLE documents DROP CONSTRAINT documents_file_type_check")
        c.execute("ALTER TABLE documents ADD CONSTRAINT documents_file_type_check CHECK (file_type IN ('pdf', 'image'))")
        c.execute("DROP TABLE schema_version")                       # 마이그레이션 도입 전에 만든 DB 는 버전 기록이 없다
    with make_client():                                              # 시작 = 기준선 마이그레이션 적용
        pass
    with psycopg.connect(TEST_DB) as c:
        d = c.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'documents_file_type_check'").fetchone()[0]
    assert "hwp" in d
