"""PostgreSQL 16 + pgvector 저장소 (FR-12). 드라이버 psycopg 3 + 연결 풀.

스키마: backend/migrations/NNN_이름.sql (물리 ERD 그대로). 시작할 때 아직 안 한 것만 번호순으로 적용 (app/migrations.py).
  documents 1─N pages · 1─0..2 summaries(방식별: default·sections) · 1─0..N keywords(요약 결과별) · 1─0..N chunks (ON DELETE CASCADE)
검색: 목록(IF-03) = ILIKE + pg_trgm GIN, 유사 문서(IF-06) = pgvector 코사인 거리(<=>) + HNSW.
접속 정보: .env 의 DATABASE_URL (NFR-05).
"""
from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal

import numpy as np
import psycopg
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from . import migrations

log = logging.getLogger("pdfbrief.db")

EMBED_DIM = 1024                       # chunks.embedding VECTOR(1024) — bge-m3

_pool: ConnectionPool | None = None


class DBUnavailable(RuntimeError):
    pass


def init(url: str) -> None:
    """마이그레이션 적용 후 연결 풀 생성. 확장(vector)이 먼저 있어야 벡터 타입을 등록할 수 있어 순서가 중요."""
    global _pool
    try:
        migrations.apply(url)
    except psycopg.OperationalError as e:
        raise DBUnavailable(f"PostgreSQL 에 연결할 수 없습니다 (DATABASE_URL 확인, DB 컨테이너 실행 여부): {e}") from e
    _pool = ConnectionPool(url, min_size=1, max_size=5, open=True,
                           kwargs={"row_factory": dict_row}, configure=register_vector)


def close() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


def _conn():
    if _pool is None:
        raise DBUnavailable("db.init() 이 호출되지 않음")
    return _pool.connection()          # with 블록이 끝나면 commit (예외면 rollback)


def truncate_all() -> None:
    """테스트용: 모든 데이터 삭제 + ID 초기화."""
    with _conn() as c:
        c.execute("TRUNCATE documents RESTART IDENTITY CASCADE")


# ---------------------------------------------------------------- 변환
def _ts(v) -> str:
    """TIMESTAMPTZ → 이 PC 현지 시각 ISO 문자열 (DB 는 UTC 로 보관)."""
    return v.astimezone().isoformat(timespec="seconds") if isinstance(v, datetime) else str(v)


def _num(v):
    return float(v) if isinstance(v, Decimal) else v


def _doc(row: dict | None) -> dict | None:
    if row is None:
        return None
    return {**row, "created_at": _ts(row["created_at"]), "extract_s": _num(row["extract_s"])}


def _cut(s: str | None, n: int) -> str | None:
    return s[:n] if isinstance(s, str) else s


def _file_name(name: str) -> str:
    """VARCHAR(255) — 너무 긴 파일명은 확장자를 살려 자른다."""
    if len(name) <= 255:
        return name
    stem, dot, ext = name.rpartition(".")
    return (stem[: 254 - len(ext)] + dot + ext) if dot and len(ext) < 20 else name[:255]


def like_pattern(q: str) -> str:
    """ILIKE 부분 일치 패턴. 검색어의 %, _, \\ 는 글자 그대로 찾는다 (DF-04, MIG-05)."""
    esc = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{esc}%"


# ---------------------------------------------------------------- documents
def create_document(file_name, stored_path, file_size, file_type, pages: list[dict], ocr_model, extract_s) -> int:
    with _conn() as c:
        doc_id = c.execute(
            "INSERT INTO documents (file_name, stored_path, file_size, file_type, page_count, ocr_used, ocr_model, extract_s)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (_file_name(file_name), str(stored_path), file_size, file_type, len(pages),
             any(p["source"] == "ocr" or p.get("ocr_regions") for p in pages),   # 그림 영역 OCR 도 OCR 사용
             _cut(ocr_model, 100), extract_s)).fetchone()["id"]
        with c.cursor() as cur:
            cur.executemany("INSERT INTO pages (document_id, page_no, text, source, blocks) VALUES (%s,%s,%s,%s,%s)",
                            [(doc_id, p["page_no"], p["text"], p["source"],
                              Jsonb(p["blocks"]) if p.get("blocks") is not None else None) for p in pages])
        return doc_id


def get_document(doc_id: int) -> dict | None:
    with _conn() as c:
        return _doc(c.execute("SELECT * FROM documents WHERE id = %s", (doc_id,)).fetchone())


def get_pages(doc_id: int) -> list[dict]:
    with _conn() as c:
        return c.execute("SELECT page_no, text, source, blocks FROM pages WHERE document_id = %s ORDER BY page_no",
                         (doc_id,)).fetchall()


# ---------------------------------------------------------------- summary (요약 결과 = 문서 × 요약 방식)
MODES = ("default", "sections")


def save_summary(doc_id: int, summary: dict, keywords: list[dict], llm: str, llm_model: str, elapsed_s: float):
    """요약 + 키워드를 한 트랜잭션으로 저장. 같은 방식의 이전 결과만 교체하고 다른 방식의 결과는 그대로 둔다 (v0.22)."""
    mode = summary.get("mode", "default")
    with _conn() as c:
        c.execute(
            "INSERT INTO summaries (document_id, overview, key_points, conclusion, mode, sections, llm, llm_model, elapsed_s)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)"
            " ON CONFLICT (document_id, mode) DO UPDATE SET overview = EXCLUDED.overview, key_points = EXCLUDED.key_points,"
            " conclusion = EXCLUDED.conclusion, sections = EXCLUDED.sections,"
            " llm = EXCLUDED.llm, llm_model = EXCLUDED.llm_model, elapsed_s = EXCLUDED.elapsed_s, created_at = now()",
            (doc_id, summary["overview"], Jsonb(summary["key_points"]), summary["conclusion"],
             mode, Jsonb(summary.get("sections") or []), llm, _cut(llm_model, 100), elapsed_s))
        c.execute("DELETE FROM keywords WHERE document_id = %s AND mode = %s", (doc_id, mode))
        with c.cursor() as cur:
            cur.executemany("INSERT INTO keywords (document_id, mode, idx, word, category, pages) VALUES (%s,%s,%s,%s,%s,%s)",
                            [(doc_id, mode, i, _cut(k["word"], 100), _cut(k["category"], 50), list(k["pages"]))
                             for i, k in enumerate(keywords)])


def get_summary(doc_id: int, mode: str | None = None) -> dict | None:
    """그 방식의 요약. mode 가 없으면 가장 최근 요약."""
    with _conn() as c:
        if mode:
            row = c.execute("SELECT * FROM summaries WHERE document_id = %s AND mode = %s", (doc_id, mode)).fetchone()
        else:
            row = c.execute("SELECT * FROM summaries WHERE document_id = %s ORDER BY created_at DESC, mode LIMIT 1",
                            (doc_id,)).fetchone()
    if not row:
        return None
    return {**row, "created_at": _ts(row["created_at"]), "elapsed_s": _num(row["elapsed_s"])}


def summary_modes(doc_id: int) -> list[str]:
    """이 문서에 저장된 요약 방식들 (기본 → 구간별 순)."""
    with _conn() as c:
        rows = c.execute("SELECT mode FROM summaries WHERE document_id = %s", (doc_id,)).fetchall()
    have = {r["mode"] for r in rows}
    return [m for m in MODES if m in have]


def get_keywords(doc_id: int, mode: str) -> list[dict]:
    with _conn() as c:
        return c.execute("SELECT word, category, pages FROM keywords WHERE document_id = %s AND mode = %s ORDER BY idx",
                         (doc_id, mode)).fetchall()


def keywords_for(doc_ids: list[int]) -> dict[int, list[str]]:
    """여러 문서의 키워드 단어를 한 번에 — 문서마다 가장 최근 요약 결과의 키워드 (유사 문서 검색 화면용)."""
    if not doc_ids:
        return {}
    with _conn() as c:
        rows = c.execute(
            "SELECT k.document_id, array_agg(k.word ORDER BY k.idx) AS words FROM keywords k"
            " JOIN (SELECT DISTINCT ON (document_id) document_id, mode FROM summaries WHERE document_id = ANY(%s)"
            "       ORDER BY document_id, created_at DESC, mode) s ON s.document_id = k.document_id AND s.mode = k.mode"
            " GROUP BY k.document_id", (doc_ids,)).fetchall()
    return {r["document_id"]: r["words"] for r in rows}


def keywords_for_results(pairs: list[tuple[int, str]]) -> dict[tuple[int, str], list[str]]:
    """(문서, 방식) 요약 결과들의 키워드 단어를 한 번에 (목록 화면용)."""
    if not pairs:
        return {}
    ids = [d for d, _ in pairs]
    modes = [m for _, m in pairs]
    with _conn() as c:
        rows = c.execute(
            "SELECT k.document_id, k.mode, array_agg(k.word ORDER BY k.idx) AS words FROM keywords k"
            " JOIN unnest(%s::bigint[], %s::varchar[]) AS r(document_id, mode)"
            "   ON r.document_id = k.document_id AND r.mode = k.mode"
            " GROUP BY k.document_id, k.mode", (ids, modes)).fetchall()
    return {(r["document_id"], r["mode"]): r["words"] for r in rows}


# ---------------------------------------------------------------- 목록·검색 (IF-03)
def list_documents(q: str | None, page: int, size: int, embed_model: str = "") -> tuple[list[dict], int]:
    """목록 행 = 요약 결과(문서 × 방식). 요약 전 문서는 mode 가 None 인 행 하나.
    같은 업로드(문서)의 결과끼리 붙여 보여 준다: 문서의 가장 최근 활동 순 → 그 안에서 최근 결과 순.
    (같은 파일을 여러 번 올리면 문서가 따로라, 붙어 있지 않으면 어느 행이 같은 업로드인지 알 수 없음 — v0.22 사용자 보고)
    검색어는 문서명, 또는 그 결과의 키워드·분류와 부분 일치."""
    where, args = "", []
    if q and q.strip():
        pat = like_pattern(q.strip())
        where = ("WHERE d.file_name ILIKE %s OR EXISTS (SELECT 1 FROM keywords k "
                 "WHERE k.document_id = d.id AND k.mode = s.mode AND (k.word ILIKE %s OR k.category ILIKE %s))")
        args = [pat, pat, pat]
    base = f"FROM documents d LEFT JOIN summaries s ON s.document_id = d.id {where}"
    with _conn() as c:
        total = c.execute(f"SELECT COUNT(*) AS n {base}", args).fetchone()["n"]
        rows = c.execute(
            f"SELECT d.*, s.mode AS summary_mode, s.created_at AS summarized_at,"
            f" (SELECT COUNT(*) FROM summaries x WHERE x.document_id = d.id) AS result_count,"
            f" ARRAY(SELECT x.mode FROM summaries x WHERE x.document_id = d.id ORDER BY x.mode) AS doc_modes,"
            f" {_index_state_sql()} AS index_state {base}"
            " ORDER BY COALESCE((SELECT MAX(x.created_at) FROM summaries x WHERE x.document_id = d.id), d.created_at) DESC,"
            " d.id DESC, s.created_at DESC NULLS LAST, s.mode"
            " LIMIT %s OFFSET %s", [embed_model, *args, size, (page - 1) * size]).fetchall()
    out = []
    for r in rows:
        r = _doc(r)
        r["summarized_at"] = _ts(r["summarized_at"]) if r["summarized_at"] is not None else None
        out.append(r)
    return out, total


# ---------------------------------------------------------------- 삭제
def delete_result(doc_id: int, mode: str | None) -> dict | None:
    """요약 결과 하나(mode) 또는 문서 전체(mode=None)를 지운다. 문서의 마지막 결과를 지우면 문서도 지운다.
    문서를 지웠으면 그 문서 행(파일 경로 정리용)을, 결과만 지웠으면 None 을 돌려준다. 없으면 KeyError."""
    with _conn() as c:
        doc = c.execute("SELECT * FROM documents WHERE id = %s FOR UPDATE", (doc_id,)).fetchone()
        if doc is None:
            raise KeyError(f"document {doc_id}")
        if mode is not None:
            n = c.execute("DELETE FROM summaries WHERE document_id = %s AND mode = %s", (doc_id, mode)).rowcount
            if n == 0:
                raise KeyError(f"summary {doc_id}/{mode}")
            c.execute("DELETE FROM keywords WHERE document_id = %s AND mode = %s", (doc_id, mode))
            left = c.execute("SELECT COUNT(*) AS n FROM summaries WHERE document_id = %s", (doc_id,)).fetchone()["n"]
            if left:
                return None
        c.execute("DELETE FROM documents WHERE id = %s", (doc_id,))   # pages·summaries·keywords·chunks 는 CASCADE
        return _doc(doc)


def documents_by_ids(ids: list[int]) -> dict[int, dict]:
    if not ids:
        return {}
    with _conn() as c:
        rows = c.execute("SELECT * FROM documents WHERE id = ANY(%s)", (ids,)).fetchall()
    return {r["id"]: _doc(r) for r in rows}


# ---------------------------------------------------------------- 색인 상태 (v0.26)
def set_index_status(doc_id: int, status: str, error: str | None = None) -> None:
    with _conn() as c:
        c.execute("UPDATE documents SET index_status = %s, index_error = %s, indexed_at = now() WHERE id = %s",
                  (status, _cut(error, 300) if error else None, doc_id))


def _index_state_sql() -> str:
    """화면에 보일 색인 상태: ok(현재 모델 청크 있음) | failed | pending(색인 중) | missing(요약됐지만 색인 없음) | NULL(요약 전).
    %s 자리 하나 = 현재 임베딩 모델 이름."""
    return ("CASE WHEN EXISTS (SELECT 1 FROM chunks ch WHERE ch.document_id = d.id AND ch.model = %s) THEN 'ok'"
            " WHEN d.index_status IN ('failed', 'pending') THEN d.index_status"
            " WHEN EXISTS (SELECT 1 FROM summaries y WHERE y.document_id = d.id) THEN 'missing' END")


def index_state(doc_id: int, model: str) -> dict:
    """문서 하나의 색인 상태 (문서 상세 화면용): {'status': ..., 'error': ...}."""
    with _conn() as c:
        r = c.execute(f"SELECT {_index_state_sql()} AS st, d.index_error AS err FROM documents d WHERE d.id = %s",
                      (model, doc_id)).fetchone()
    return {"status": r["st"] if r else None, "error": r["err"] if r and r["st"] == "failed" else None}


def index_counts(model: str) -> dict:
    """요약된 문서 수, 그중 현재 모델로 색인된 수·실패 수 (유사 검색 안내용)."""
    with _conn() as c:
        return c.execute(
            "SELECT COUNT(*) AS summarized,"
            " COUNT(*) FILTER (WHERE EXISTS (SELECT 1 FROM chunks ch WHERE ch.document_id = d.id AND ch.model = %s)) AS indexed,"
            " COUNT(*) FILTER (WHERE d.index_status = 'failed' AND NOT EXISTS"
            "   (SELECT 1 FROM chunks ch WHERE ch.document_id = d.id AND ch.model = %s)) AS failed"
            " FROM documents d WHERE EXISTS (SELECT 1 FROM summaries s WHERE s.document_id = d.id)",
            (model, model)).fetchone()


# ---------------------------------------------------------------- 임베딩 (IF-06)
def save_chunks(doc_id: int, chunks: list[dict], model: str):
    with _conn() as c:
        c.execute("DELETE FROM chunks WHERE document_id = %s", (doc_id,))
        with c.cursor() as cur:
            cur.executemany(
                "INSERT INTO chunks (document_id, idx, page_no, text, model, embedding) VALUES (%s,%s,%s,%s,%s,%s)",
                [(doc_id, i, ch["page_no"], ch["text"], _cut(model, 100), np.asarray(ch["vector"], dtype=np.float32))
                 for i, ch in enumerate(chunks)])


def chunks_for(doc_id: int, model: str) -> list[dict]:
    """한 문서의 청크 전부 (기본키로 조회). 문서 하나의 청크는 적어 HNSW 필터 대신 호출 쪽에서 직접 순위를 매긴다."""
    with _conn() as c:
        rows = c.execute("SELECT idx, page_no, text, embedding FROM chunks WHERE document_id = %s AND model = %s ORDER BY idx",
                         (doc_id, model)).fetchall()
    return [{**r, "embedding": np.asarray(r["embedding"].to_numpy() if hasattr(r["embedding"], "to_numpy") else r["embedding"],
                                          dtype=np.float32)} for r in rows]


def indexed_count(model: str) -> int:
    with _conn() as c:
        return c.execute("SELECT COUNT(DISTINCT document_id) AS n FROM chunks WHERE model = %s",
                         (model,)).fetchone()["n"]


def document_centroid(doc_id: int, model: str) -> np.ndarray | None:
    """문서 청크들의 평균 벡터 (문서 기준 유사 검색)."""
    with _conn() as c:
        row = c.execute("SELECT AVG(embedding) AS v FROM chunks WHERE document_id = %s AND model = %s",
                        (doc_id, model)).fetchone()
    v = row["v"]
    if v is None:
        return None
    return np.asarray(v.to_numpy() if hasattr(v, "to_numpy") else v, dtype=np.float32)   # AVG 는 Vector 객체로 옴


def nearest_documents(vector, model: str, top_k: int, exclude: int | None = None) -> list[tuple[int, float]]:
    """코사인 거리(<=>)가 가까운 청크를 HNSW 인덱스로 찾고, 문서별 최고 유사도로 묶어 상위 top_k 문서."""
    v = np.asarray(vector, dtype=np.float32)
    with _conn() as c:
        rows = c.execute(
            "SELECT document_id, 1 - (embedding <=> %s) AS score FROM chunks"
            " WHERE model = %s AND document_id IS DISTINCT FROM %s"
            " ORDER BY embedding <=> %s LIMIT %s",
            (v, model, exclude, v, max(50, top_k * 20))).fetchall()
    best: dict[int, float] = {}
    for r in rows:                                  # 거리 순이므로 문서별 첫 행이 최고 점수
        best.setdefault(r["document_id"], float(r["score"]))
    return sorted(best.items(), key=lambda x: -x[1])[:top_k]


def ranked_document_files(vector, model: str) -> list[dict]:
    """문서 기준 검색: 청크 수나 재업로드 수에 잘리지 않게 모든 문서를 최고 점수순으로 반환."""
    v = np.asarray(vector, dtype=np.float32)
    with _conn() as c:
        return c.execute(
            "SELECT d.id AS document_id, d.stored_path, MAX(1 - (ch.embedding <=> %s)) AS score"
            " FROM chunks ch JOIN documents d ON d.id = ch.document_id"
            " WHERE ch.model = %s GROUP BY d.id ORDER BY score DESC, d.id",
            (v, model)).fetchall()


def documents_without_chunks(model: str) -> list[int]:
    with _conn() as c:
        rows = c.execute("SELECT d.id FROM documents d WHERE NOT EXISTS "                 # 요약된 문서만 (v0.26)
                         "(SELECT 1 FROM chunks ch WHERE ch.document_id = d.id AND ch.model = %s)"
                         " AND EXISTS (SELECT 1 FROM summaries s WHERE s.document_id = d.id) ORDER BY d.id",
                         (model,)).fetchall()
    return [r["id"] for r in rows]


def upload_paths() -> list[str]:
    with _conn() as c:
        return [row["stored_path"] for row in c.execute("SELECT stored_path FROM documents").fetchall()]


def recover_pending_indexes() -> None:
    with _conn() as c:
        c.execute("UPDATE documents SET index_status = 'failed', index_error = %s WHERE index_status = 'pending'",
                  ("서버 중단으로 색인이 완료되지 않았습니다. 다시 색인해 주세요.",))
