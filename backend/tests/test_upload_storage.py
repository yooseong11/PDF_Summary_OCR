"""업로드 저장 실패 시 파일 정리 (DB 없이 실패 경로 검증)."""
from pathlib import Path

import pytest

from app.services import documents


@pytest.mark.parametrize("converted", [None, b"preview"])
def test_database_failure_removes_upload_files(tmp_path, monkeypatch, converted):
    def fail(*args):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(documents.db, "create_document", fail)
    cfg = {"storage": {"data_dir": str(tmp_path)}}
    with pytest.raises(RuntimeError, match="database unavailable"):
        documents.store_upload(cfg, b"original", "report.docx", "office",
                                ([], None, 0.1, converted), None)
    assert list((tmp_path / "uploads").iterdir()) == []


def test_partial_preview_write_failure_removes_both_files(tmp_path, monkeypatch):
    write = Path.write_bytes

    def fail_preview(path, data):
        if path.suffix == ".pdf":
            write(path, b"partial")
            raise OSError("disk full")
        return write(path, data)

    monkeypatch.setattr(Path, "write_bytes", fail_preview)
    cfg = {"storage": {"data_dir": str(tmp_path)}}
    with pytest.raises(OSError, match="disk full"):
        documents.store_upload(cfg, b"original", "report.docx", "office",
                                ([], None, 0.1, b"preview"), None)
    assert list((tmp_path / "uploads").iterdir()) == []
