"""PostgreSQL 전환으로 생긴 동작 (스키마 제약, 검색어 이스케이프, pgvector)."""
from __future__ import annotations

import json

import psycopg
import pytest

from app import db
from app.services.ai import FakeAI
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


class LongAI(FakeAI):
    def chat(self, llm, system, prompt, schema=None, on_text=None):
        raw, m = super().chat(llm, system, prompt, schema, on_text=on_text)
        if schema:
            d = json.loads(raw)
            d["keywords"] = [{"word": "가" * 150, "category": "분" * 80}]
            raw = json.dumps(d, ensure_ascii=False)
        return raw, m


def test_long_keyword_and_filename_fit_column_limits(client, digital_pdf):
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

