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


def test_restart_removes_only_uncommitted_marked_files(tmp_path, monkeypatch):
    import json
    folder = tmp_path / "uploads"
    folder.mkdir()
    stem = "a" * 32
    original = folder / (stem + ".docx")
    preview = folder / (stem + ".pdf")
    original.write_bytes(b"incomplete")
    preview.write_bytes(b"partial preview")
    marker = folder / (stem + ".pending.json")
    marker.write_text(json.dumps([original.name, preview.name]))
    unrelated = folder / "existing.pdf"
    unrelated.write_bytes(b"keep")
    monkeypatch.setattr(documents.db, "upload_paths", lambda: [])
    documents.recover_upload_files({"storage": {"data_dir": str(tmp_path)}})
    assert list(folder.iterdir()) == [unrelated]


def test_restart_preserves_committed_upload_even_if_marker_remains(tmp_path, monkeypatch):
    import json
    folder = tmp_path / "uploads"
    folder.mkdir()
    original = folder / ("b" * 32 + ".pdf")
    original.write_bytes(b"committed")
    marker = folder / ("b" * 32 + ".pending.json")
    marker.write_text(json.dumps([original.name]))
    monkeypatch.setattr(documents.db, "upload_paths", lambda: [str(original)])
    documents.recover_upload_files({"storage": {"data_dir": str(tmp_path)}})
    assert original.read_bytes() == b"committed" and not marker.exists()


def test_invalid_recovery_marker_cannot_delete_outside_upload_folder(tmp_path, monkeypatch):
    import json
    folder = tmp_path / "uploads"
    folder.mkdir()
    other = tmp_path / "outside.pdf"
    other.write_bytes(b"keep")
    marker = folder / ("c" * 32 + ".pending.json")
    marker.write_text(json.dumps(["../outside.pdf"]))
    monkeypatch.setattr(documents.db, "upload_paths", lambda: [])
    documents.recover_upload_files({"storage": {"data_dir": str(tmp_path)}})
    assert other.exists() and marker.exists()
