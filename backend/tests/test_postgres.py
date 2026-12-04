"""PostgreSQL 전환으로 생긴 동작 (스키마 제약, 검색어 이스케이프, pgvector, SQLite 이전)."""
from __future__ import annotations

import json
import sqlite3

import numpy as np
import psycopg
import pytest

from app import db
from scripts.migrate_sqlite import migrate
from conftest import TEST_DB, upload


def test_like_pattern_escapes_wildcards():                       # DF-04 / MIG-05
    assert db.like_pattern("50%_할인\\") == "%50\\%\\_할인\\\\%"


def test_search_wildcards_are_literal(client, digital_pdf):
    upload(client, digital_pdf, "회의록_11월.pdf")
    upload(client, digital_pdf, "보고서.pdf")
    assert client.get("/api/documents", params={"q": "%"}).json()["total"] == 0      # 예전(SQLite LIKE)엔 전체가 나옴
    assert [i["file_name"] for i in client.get("/api/documents", params={"q": "_"}).json()["items"]] == ["회의록_11월.pdf"]


def test_schema_constraints_and_cascade(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    client.post(f"/api/documents/{doc}/summary", json={})
    with psycopg.connect(TEST_DB) as c:
        with pytest.raises(psycopg.errors.CheckViolation):            # llm 은 local | openai 만
            c.execute("UPDATE summaries SET llm = 'ollama' WHERE document_id = %s", (doc,))
        c.rollback()
        counts = lambda: [c.execute(f"SELECT COUNT(*) FROM {t} WHERE document_id = %s", (doc,)).fetchone()[0]
                          for t in ("pages", "summaries", "keywords", "chunks")]
        assert all(n > 0 for n in counts())
        c.execute("DELETE FROM documents WHERE id = %s", (doc,))       # ON DELETE CASCADE
        assert counts() == [0, 0, 0, 0]


def test_long_keyword_and_filename_fit_column_limits(client, digital_pdf):
    from app.services.ai import FakeAI

    class LongAI(FakeAI):
        def chat(self, llm, system, prompt, schema=None):
            raw, m = super().chat(llm, system, prompt, schema)
            if schema:
                d = json.loads(raw)
                d["keywords"] = [{"word": "가" * 150, "category": "분" * 80}]
                raw = json.dumps(d, ensure_ascii=False)
            return raw, m

    client.app.state.ai = LongAI()
    long_name = "아" * 300 + ".pdf"
    doc = upload(client, digital_pdf, long_name).json()["document_id"]
    j = client.post(f"/api/documents/{doc}/summary", json={}).json()
    detail = client.get(f"/api/documents/{doc}").json()
    assert len(detail["file_name"]) == 255 and detail["file_name"].endswith(".pdf")
    assert len(detail["keywords"][0]["word"]) == 100 and len(detail["keywords"][0]["category"]) == 50
    assert j["keywords"][0]["word"].startswith("가")


def test_created_at_is_local_time_with_offset(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    ts = client.get(f"/api/documents/{doc}").json()["created_at"]
    assert ts[19] in "+-" and ts[:10] == __import__("datetime").date.today().isoformat()


def test_vector_column_dimension(client, digital_pdf, scanned_pdf):
    a = upload(client, digital_pdf, "a.pdf").json()["document_id"]
    client.post(f"/api/documents/{a}/summary", json={})
    with psycopg.connect(TEST_DB) as c:
        assert c.execute("SELECT vector_dims(embedding) FROM chunks LIMIT 1").fetchone()[0] == 1024
        idx = {r[0] for r in c.execute("SELECT indexname FROM pg_indexes WHERE tablename = 'chunks'")}
    assert "ix_chunks_embedding_hnsw" in idx


def test_db_down_returns_msg05(client, monkeypatch):
    def boom(*a, **k):
        raise psycopg.OperationalError("connection refused")
    monkeypatch.setattr(db, "list_documents", boom)
    r = client.get("/api/documents")
    assert r.status_code == 503 and r.json()["error"]["msg_id"] == "MSG-05"


def test_db_unavailable_returns_msg05_not_500(client, monkeypatch):
    """풀이 없거나 첫 접속이 실패한 DBUnavailable 도 OperationalError 와 같은 503 (예전엔 500 INTERNAL)."""
    def boom(*a, **k):
        raise db.DBUnavailable("db.init() 이 호출되지 않음")
    monkeypatch.setattr(db, "list_documents", boom)
    r = client.get("/api/documents")
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "DB_UNAVAILABLE" and r.json()["error"]["msg_id"] == "MSG-05"


def test_init_reports_unreachable_db():
    with pytest.raises(db.DBUnavailable, match="DATABASE_URL"):
        db.init("postgresql://nobody:x@127.0.0.1:1/none?connect_timeout=2")


def test_migrate_from_sqlite(tmp_path, make_client):
    """v0.05 SQLite 스키마로 만든 데이터 → PostgreSQL. ID 유지, 차원 다른 청크 건너뜀, 재실행 안전."""
    src = tmp_path / "old.db"
    con = sqlite3.connect(src)
    con.executescript("""
    CREATE TABLE documents (id INTEGER PRIMARY KEY, file_name TEXT, stored_path TEXT, file_size INTEGER, file_type TEXT,
      page_count INTEGER, ocr_used INTEGER, ocr_model TEXT, extract_s REAL, created_at TEXT);
    CREATE TABLE pages (document_id INTEGER, page_no INTEGER, text TEXT, source TEXT);
    CREATE TABLE summaries (document_id INTEGER, overview TEXT, key_points TEXT, conclusion TEXT, llm TEXT,
      llm_model TEXT, elapsed_s REAL, created_at TEXT);
    CREATE TABLE keywords (document_id INTEGER, idx INTEGER, word TEXT, category TEXT, pages TEXT);
    CREATE TABLE chunks (document_id INTEGER, idx INTEGER, page_no INTEGER, text TEXT, model TEXT, vector BLOB);
    """)
    con.execute("INSERT INTO documents VALUES (7,'옛 문서.pdf','/x/a.pdf',100,'pdf',1,0,NULL,1.5,'2026-11-28T09:53:00')")
    con.execute("INSERT INTO pages VALUES (7,1,'원문','text_layer')")
    con.execute("INSERT INTO summaries VALUES (7,'개요','[{\"title\":\"t\",\"description\":\"d\"}]','결론','local','m',3.2,'2026-11-28T09:54:00')")
    con.execute("INSERT INTO keywords VALUES (7,0,'원문','주제','[1]')")
    con.execute("INSERT INTO chunks VALUES (7,0,1,'원문','bge-m3:Q8_0',?)", (np.ones(1024, np.float32).tobytes(),))
    con.execute("INSERT INTO chunks VALUES (7,1,1,'원문','fake-embed',?)", (np.ones(256, np.float32).tobytes(),))
    con.commit(); con.close()

    with make_client() as c:                         # 스키마 준비
        pass
    stats = migrate(src, TEST_DB)
    assert stats == {"documents": 1, "skipped": 0, "chunks": 1, "chunks_skipped": 1}
    assert migrate(src, TEST_DB)["skipped"] == 1     # 다시 실행해도 중복 없음
    with make_client() as c:
        d = c.get("/api/documents/7").json()
        assert d["file_name"] == "옛 문서.pdf" and d["summary"]["key_points"][0]["title"] == "t"
        assert d["keywords"] == [{"word": "원문", "category": "주제", "pages": [1]}]
        new = upload(c, open(__import__("conftest").SAMPLES / "ko_report.pdf", "rb").read(), "n.pdf").json()
        assert new["document_id"] == 8               # 자동 번호가 옮긴 ID 뒤로 이어짐
