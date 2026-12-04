"""원본 바이트 기준 중복 제거와 후보 잘림 회귀 검증 (실제 파일 사용)."""
from app.services.search import _distinct_files
from app.services import search
from app.services.ai import FakeAI


def test_same_name_different_content_and_renamed_duplicate(tmp_path):
    current_path = tmp_path / "current" / "report.pdf"
    current_path.parent.mkdir()
    current_path.write_bytes(b"current")
    current = {"id": 1, "stored_path": str(current_path)}
    rows = []
    for doc_id, name, content in [(2, "renamed.pdf", b"current"),
                                  (3, "report.pdf", b"other"),
                                  (4, "duplicate.pdf", b"other"),
                                  (5, "last.pdf", b"last")]:
        path = tmp_path / name
        path.write_bytes(content)
        rows.append({"document_id": doc_id, "stored_path": str(path), "score": 1 - doc_id / 100})
    assert _distinct_files(rows, current, 5) == [(3, 0.97), (5, 0.95)]


def test_duplicates_do_not_hide_candidates_after_first_thirty(tmp_path):
    original = tmp_path / "original"
    original.write_bytes(b"current")
    current = {"id": 1, "stored_path": str(original)}
    rows = [{"document_id": i, "stored_path": str(original), "score": 1.0} for i in range(2, 42)]
    for i in range(42, 48):
        path = tmp_path / str(i)
        path.write_bytes(str(i).encode())
        rows.append({"document_id": i, "stored_path": str(path), "score": 0.8})
    assert [doc_id for doc_id, _ in _distinct_files(rows, current, 5)] == list(range(42, 47))


def test_missing_originals_are_not_merged(tmp_path):
    missing = str(tmp_path / "missing")
    current = {"id": 1, "stored_path": missing}
    rows = [{"document_id": i, "stored_path": missing, "score": 0.8} for i in range(1, 4)]
    assert _distinct_files(rows, current, 5) == [(2, 0.8), (3, 0.8)]


def test_document_search_uses_complete_ranking_before_limit(monkeypatch, tmp_path):
    original = tmp_path / "original"
    original.write_bytes(b"current")
    other = tmp_path / "other"
    other.write_bytes(b"other")
    monkeypatch.setattr(search.db, "get_document", lambda _: {"id": 1, "stored_path": str(original)})
    monkeypatch.setattr(search.db, "indexed_count", lambda _: 41)
    monkeypatch.setattr(search.db, "document_centroid", lambda *_: [1.0])
    rows = [{"document_id": i, "stored_path": str(original), "score": 1.0} for i in range(2, 42)]
    rows.append({"document_id": 42, "stored_path": str(other), "score": 0.75})
    monkeypatch.setattr(search.db, "ranked_document_files", lambda *_: rows)
    monkeypatch.setattr(search.db, "nearest_documents", lambda *_args, **_kwargs: (_ for _ in ()).throw(
        AssertionError("문서 검색이 잘린 후보를 사용하면 안 됨")))
    assert search.similar(FakeAI(), {}, document_id=1, top_k=5) == ([(42, 0.75)], 41)
