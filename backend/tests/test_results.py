"""v0.22 요약 결과 보관·삭제: 방식(기본·구간별)마다 따로 저장·조회·다운로드, 결과별 삭제(마지막이면 파일·원문까지)."""
from __future__ import annotations

from pathlib import Path

import psycopg
import pytest

from app import db
from conftest import TEST_DB, upload
from test_office import _office_xml_bytes, _stub_bin


@pytest.fixture
def client(make_client):
    """짧은 샘플도 구간이 나뉘도록 구간 최소 글자 수를 낮춤 (test_api.test_section_summary_mode 와 같은 설정)."""
    with make_client(patch={"summary": {"sections": {"min_chars": 100}}}) as c:
        yield c


def _summarize(client, doc, mode):
    r = client.post(f"/api/documents/{doc}/summary", json={"mode": mode})
    assert r.status_code == 200, r.text
    return r.json()


def _stored(doc_id) -> Path:
    with psycopg.connect(TEST_DB) as c:
        return Path(c.execute("SELECT stored_path FROM documents WHERE id = %s", (doc_id,)).fetchone()[0])


# ---------------------------------------------------------------- 방식별 보관·조회
def test_both_modes_kept_and_viewable(client, digital_pdf):
    doc = upload(client, digital_pdf, "보고서.pdf").json()["document_id"]
    _summarize(client, doc, "default")
    _summarize(client, doc, "sections")                                # 예전엔 기본 결과를 덮어씀

    latest = client.get(f"/api/documents/{doc}").json()
    assert latest["modes"] == ["default", "sections"] and latest["summary"]["mode"] == "sections"
    d = client.get(f"/api/documents/{doc}", params={"mode": "default"}).json()
    s = client.get(f"/api/documents/{doc}", params={"mode": "sections"}).json()
    assert d["summary"]["mode"] == "default" and d["summary"]["sections"] == []
    assert s["summary"]["mode"] == "sections" and s["summary"]["sections"]
    assert d["keywords"] and s["keywords"]                             # 키워드도 결과마다


def test_resummarize_same_mode_replaces_only_that_mode(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    _summarize(client, doc, "default")
    _summarize(client, doc, "sections")
    _summarize(client, doc, "default")
    with psycopg.connect(TEST_DB) as c:
        assert c.execute("SELECT COUNT(*) FROM summaries WHERE document_id = %s", (doc,)).fetchone()[0] == 2
        n = c.execute("SELECT mode, COUNT(*) FROM keywords WHERE document_id = %s GROUP BY mode ORDER BY mode", (doc,)).fetchall()
    assert [m for m, _ in n] == ["default", "sections"]                # 다시 요약해도 다른 방식 키워드는 남음
    assert client.get(f"/api/documents/{doc}").json()["summary"]["mode"] == "default"   # 가장 최근


def test_list_rows_are_results(client, digital_pdf):
    a = upload(client, digital_pdf, "a.pdf").json()["document_id"]
    b = upload(client, digital_pdf, "b.pdf").json()["document_id"]     # 요약 전
    _summarize(client, a, "default")
    _summarize(client, a, "sections")
    j = client.get("/api/documents").json()
    assert j["total"] == 3
    rows = [(i["document_id"], i["mode"], i["result_count"], i["summarized"]) for i in j["items"]]
    assert rows == [(a, "sections", 2, True), (a, "default", 2, True), (b, None, 0, False)]   # 최근 결과 순
    assert all(i["keywords"] for i in j["items"][:2]) and j["items"][2]["keywords"] == []
    assert j["items"][0]["summarized_at"]
    assert [i["doc_modes"] for i in j["items"]] == [["default", "sections"], ["default", "sections"], []]


def test_list_keeps_same_upload_together(client, digital_pdf):
    """같은 파일을 두 번 올리면 문서가 따로다. 결과가 시간상 섞여도 같은 업로드의 행끼리 붙어 나온다 (v0.22 사용자 보고)."""
    a = upload(client, digital_pdf, "같은이름.pdf").json()["document_id"]
    b = upload(client, digital_pdf, "같은이름.pdf").json()["document_id"]
    _summarize(client, a, "default")
    _summarize(client, b, "default")
    _summarize(client, a, "sections")                                  # a 최근 → a 두 행이 먼저, 그다음 b
    c = upload(client, digital_pdf, "새문서.pdf").json()["document_id"]   # 요약 전이지만 가장 최근 업로드 → 맨 위
    rows = [(i["document_id"], i["mode"]) for i in client.get("/api/documents").json()["items"]]
    assert rows == [(c, None), (a, "sections"), (a, "default"), (b, "default")]


def test_download_by_mode(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    _summarize(client, doc, "sections")
    _summarize(client, doc, "default")
    txt = lambda **p: client.get(f"/api/documents/{doc}/download", params={"format": "txt", **p})
    assert "■ 구간별 요약" in txt(mode="sections").content.decode("utf-8-sig")
    assert "■ 구간별 요약" not in txt(mode="default").content.decode("utf-8-sig")
    assert "■ 구간별 요약" not in txt().content.decode("utf-8-sig")   # 생략하면 가장 최근(default)


def test_download_missing_mode_404(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    _summarize(client, doc, "default")
    assert client.get(f"/api/documents/{doc}/download", params={"format": "txt", "mode": "sections"}).status_code == 404


# ---------------------------------------------------------------- 삭제
def test_delete_one_result_keeps_document(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    _summarize(client, doc, "default")
    _summarize(client, doc, "sections")
    r = client.delete(f"/api/documents/{doc}", params={"mode": "sections"})
    assert r.status_code == 200 and r.json() == {"document_id": doc, "mode": "sections", "document_deleted": False}
    assert _stored(doc).exists()                                         # 다른 결과가 남아 파일 유지
    d = client.get(f"/api/documents/{doc}").json()
    assert d["modes"] == ["default"] and d["summary"]["mode"] == "default"
    with psycopg.connect(TEST_DB) as c:
        assert c.execute("SELECT COUNT(*) FROM keywords WHERE document_id = %s AND mode = 'sections'", (doc,)).fetchone()[0] == 0


def test_delete_last_result_removes_file_and_rows(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    _summarize(client, doc, "default")
    path = _stored(doc)
    assert path.exists()
    r = client.delete(f"/api/documents/{doc}", params={"mode": "default"})
    assert r.json()["document_deleted"] is True
    assert not path.exists()                                             # 업로드 원본 삭제 (용량)
    assert client.get(f"/api/documents/{doc}").status_code == 404
    with psycopg.connect(TEST_DB) as c:
        for t in ("pages", "summaries", "keywords", "chunks"):
            assert c.execute(f"SELECT COUNT(*) FROM {t} WHERE document_id = %s", (doc,)).fetchone()[0] == 0, t


def test_delete_unsummarized_document(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    path = _stored(doc)
    assert client.delete(f"/api/documents/{doc}").json()["document_deleted"] is True
    assert not path.exists() and client.get("/api/documents").json()["total"] == 0


def test_delete_not_found(client, digital_pdf):
    assert client.delete("/api/documents/999").status_code == 404
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    _summarize(client, doc, "default")
    assert client.delete(f"/api/documents/{doc}", params={"mode": "sections"}).status_code == 404   # 없는 결과
    assert client.delete(f"/api/documents/{doc}", params={"mode": "bogus"}).status_code == 422


def test_delete_office_removes_converted_pdf(make_client, tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.extract.inputs.office_fonts.installed_families", lambda: {})
    with make_client(patch={"office": {"bin": _stub_bin(tmp_path, monkeypatch)}}) as c:
        doc = upload(c, _office_xml_bytes("word/document.xml"), "보고서.docx").json()["document_id"]
        _summarize(c, doc, "default")
        src = _stored(doc)
        sidecar = src.with_suffix(".pdf")
        assert src.exists() and sidecar.exists()
        assert c.delete(f"/api/documents/{doc}", params={"mode": "default"}).json()["document_deleted"] is True
        assert not src.exists() and not sidecar.exists()                 # 원본 + 변환 PDF 둘 다


def test_delete_never_touches_files_outside_uploads(client, digital_pdf, tmp_path):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    outside = tmp_path / "keep.pdf"
    outside.write_bytes(b"%PDF-")
    with psycopg.connect(TEST_DB) as c:
        c.execute("UPDATE documents SET stored_path = %s WHERE id = %s", (str(outside), doc))
    assert client.delete(f"/api/documents/{doc}").json()["document_deleted"] is True
    assert outside.exists()


# ---------------------------------------------------------------- 이전 DB 변환
# v0.21 스키마 그대로 (제약 포함) — 변환 뒤에도 llm·mode 검사 등이 남는지까지 보려고 똑같이 만든다
OLD_SUMMARIES = """CREATE TABLE summaries (
    document_id BIGINT       PRIMARY KEY REFERENCES documents (id) ON DELETE CASCADE,
    overview    TEXT         NOT NULL,
    key_points  JSONB        NOT NULL CHECK (jsonb_typeof(key_points) = 'array'),
    conclusion  TEXT         NOT NULL,
    llm         VARCHAR(10)  NOT NULL CHECK (llm IN ('local', 'openai')),
    llm_model   VARCHAR(100) NOT NULL,
    elapsed_s   NUMERIC(8,2),
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),
    mode        VARCHAR(10)  NOT NULL DEFAULT 'default' CHECK (mode IN ('default', 'sections')),
    sections    JSONB        NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(sections) = 'array'))"""
OLD_KEYWORDS = """CREATE TABLE keywords (
    document_id BIGINT       NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    idx         SMALLINT     NOT NULL CHECK (idx >= 0),
    word        VARCHAR(100) NOT NULL,
    category    VARCHAR(50)  NOT NULL,
    pages       INTEGER[]    NOT NULL DEFAULT '{}',
    PRIMARY KEY (document_id, idx))"""


def test_migrates_old_one_summary_schema(make_client):
    """v0.21 이전 스키마(문서당 요약 1건, 키워드에 mode 없음)를 시작할 때 바꾸고, 기존 결과·키워드를 잃지 않는다."""
    with make_client():                                                  # 테스트 DB 에 현재 스키마 적용
        pass
    with psycopg.connect(TEST_DB, autocommit=True) as c:
        c.execute("DROP TABLE keywords; DROP TABLE summaries")
        c.execute("DROP TABLE schema_version")                          # 마이그레이션 도입 전에 만든 DB 는 버전 기록이 없다
        c.execute(OLD_SUMMARIES)
        c.execute(OLD_KEYWORDS)
        doc = c.execute("INSERT INTO documents (file_name, stored_path, file_size, file_type, page_count)"
                        " VALUES ('old.pdf', '/nowhere/old.pdf', 1, 'pdf', 1) RETURNING id").fetchone()[0]
        c.execute("INSERT INTO summaries (document_id, overview, key_points, conclusion, llm, llm_model, mode)"
                  " VALUES (%s, '개요', '[]', '결론', 'local', 'm', 'sections')", (doc,))
        c.execute("INSERT INTO keywords (document_id, idx, word, category) VALUES (%s, 0, '예산', '재무')", (doc,))
    try:
        db.init(TEST_DB)                                                 # 시작할 때처럼 스키마 적용 (두 번 해도 안전)
        db.init(TEST_DB)
        db.close()
        with psycopg.connect(TEST_DB) as c:
            pk = {r[0]: r[1] for r in c.execute(
                "SELECT conrelid::regclass::text, pg_get_constraintdef(oid) FROM pg_constraint"
                " WHERE contype = 'p' AND conrelid IN ('summaries'::regclass, 'keywords'::regclass)")}
            kw = c.execute("SELECT mode, word FROM keywords WHERE document_id = %s", (doc,)).fetchall()
        assert pk == {"summaries": "PRIMARY KEY (document_id, mode)", "keywords": "PRIMARY KEY (document_id, mode, idx)"}
        assert kw == [("sections", "예산")]                              # 기존 키워드가 그 결과(구간별)에 붙음
    finally:                                                             # 다음 테스트를 위해 두 테이블을 현재 스키마로 새로 만듦
        with psycopg.connect(TEST_DB, autocommit=True) as c:
            c.execute("DROP TABLE IF EXISTS keywords; DROP TABLE IF EXISTS summaries; DROP TABLE IF EXISTS schema_version")
        db.init(TEST_DB)                                                 # 버전 기록이 없으니 기준선이 다시 적용된다
        db.close()
