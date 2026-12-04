"""유사 문서 검색 (FR-14, IF-06).

요약이 끝난 문서는 본문을 청크로 나눠 임베딩해 저장한다(백그라운드).
- 색인 결과는 문서마다 기록한다 (documents.index_status = pending | ok | failed, index_error) — 실패가 화면에 드러나게 (v0.26)
- 임베딩 서버가 '입력이 너무 길다' 로 거절하면 그 청크를 반으로 나눠 다시 보낸다. 묶음이 실패하면 하나씩 다시 —
  청크 하나 때문에 문서 전체가 빠지지 않게 (실측: 800자 청크가 515~798토큰 → 서버 한도 512토큰 초과)
- 질의 문장: 질의 벡터와 각 문서 청크의 최대 유사도
- 기준 문서: 그 문서 청크들의 평균 벡터로 같은 방식 (자기 자신 제외)
유사도 계산은 PostgreSQL pgvector 가 한다 (코사인 거리 <=>, HNSW 인덱스).
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path
import re

import numpy as np

from .. import config, db
from ..errors import AIFailed, AITimeout, AIUnavailable, IndexFailed, NotFound
from .ai import AIService
from . import execution
from .textutil import strip_block_markers


log = logging.getLogger("pdfbrief.search")


def chunk_pages(pages: list[dict], size: int) -> list[dict]:
    """문단 경계를 살려 size 글자 안팎의 조각으로 [{page_no, text}]."""
    out = []
    for p in pages:
        buf = ""
        for para in [x.strip() for x in strip_block_markers(p["text"]).split("\n") if x.strip()]:   # [종류] 표시는 색인 제외
            if buf and len(buf) + len(para) > size:
                out.append({"page_no": p["page_no"], "text": buf})
                buf = ""
            while len(para) > size:
                out.append({"page_no": p["page_no"], "text": para[:size]})
                para = para[size:]
            buf = f"{buf}\n{para}" if buf else para
        if buf:
            out.append({"page_no": p["page_no"], "text": buf})
    return out


EMBED_BATCH = 16
MIN_SPLIT_CHARS = 40                    # 이보다 짧으면 더 나누지 않음 (같은 오류가 반복되면 실패로)
_TOO_LONG = re.compile(r"too large|physical batch|exceeds? the context|context length|too long", re.I)


def _too_long(e: Exception) -> bool:
    return bool(_TOO_LONG.search(str(e)))


def _halves(text: str) -> tuple[str, str]:
    """가운데에서 가장 가까운 줄바꿈·띄어쓰기에서 둘로 (없으면 정확히 반)."""
    mid = len(text) // 2
    cut = max(text.rfind("\n", 0, mid), text.rfind(" ", 0, mid))
    if cut < len(text) // 4:                          # 앞쪽 너무 멀리면 뒤쪽 경계, 그것도 없으면 반
        nxt = [i for i in (text.find("\n", mid), text.find(" ", mid)) if i != -1]
        cut = min(nxt) if nxt and min(nxt) < len(text) * 3 // 4 else mid
    return text[:cut].strip(), text[cut:].strip()


def _check(v: list, n: int) -> None:
    """v0.25 응답 검증 — 개수·차원이 맞지 않으면 다시 보내도 소용없으므로 바로 실패."""
    if len(v) != n:
        raise AIFailed(f"임베딩 응답 개수 {len(v)} ≠ 요청 문단 수 {n}")
    if any(len(vector) != db.EMBED_DIM for vector in v):
        raise AIFailed(f"임베딩 차원이 DB 컬럼 VECTOR({db.EMBED_DIM})과 다름")


def _embed_chunks(ai: AIService, chunks: list[dict], depth: int = 0) -> tuple[list[dict], str]:
    """청크들을 임베딩해 [{page_no, text, vector}] (너무 긴 청크는 나뉘어 여러 개가 될 수 있음)."""
    try:
        v, model = ai.embed([c["text"] for c in chunks])
    except (AIUnavailable, AITimeout):
        raise                                          # 모델이 없거나 느림 — 나눠도 소용없음
    except AIFailed as e:
        if len(chunks) > 1:                            # 묶음 실패 → 하나씩 (문제 청크만 골라내기)
            out, model = [], ai.embed_model()
            for c in chunks:
                part, model = _embed_chunks(ai, [c], depth)
                out += part
            return out, model
        c = chunks[0]
        if _too_long(e) and len(c["text"]) > MIN_SPLIT_CHARS and depth < 8:
            a, b = _halves(c["text"])
            log.info("임베딩 입력이 길어 청크를 나눔 page=%s %d자 → %d+%d자", c["page_no"], len(c["text"]), len(a), len(b))
            pa, model = _embed_chunks(ai, [{**c, "text": a}], depth + 1)
            pb, model = _embed_chunks(ai, [{**c, "text": b}], depth + 1)
            return pa + pb, model
        raise
    _check(v, len(chunks))
    return [{**c, "vector": vec} for c, vec in zip(chunks, v)], model


def embed_all(chunks, ai):
    done, model = [], ai.embed_model()
    for i in range(0, len(chunks), EMBED_BATCH):
        part, model = _embed_chunks(ai, chunks[i:i + EMBED_BATCH])
        done.extend(part)
    return done, model


def index_document(doc_id: int, ai: AIService, cfg: dict) -> int:
    pages = db.get_pages(doc_id)
    chunks = chunk_pages(pages, config.settings(cfg).search.chunk_chars)
    if not chunks:
        return 0
    done, model = execution.compute("index", cfg, ai, (chunks,), None)
    execution.check()
    db.save_chunks(doc_id, done, model)
    log.info("indexed document=%s chunks=%d (원래 %d) model=%s", doc_id, len(done), len(chunks), model)
    return len(done)


def friendly_error(e: Exception) -> str:
    """화면에 보여 줄 짧은 실패 이유 (자세한 내용은 로그)."""
    if isinstance(e, AIUnavailable):
        return "임베딩 모델을 쓸 수 없습니다 (모델 목록에서 상태 확인)"
    if isinstance(e, AITimeout):
        return "임베딩 모델 응답 시간 초과"
    if _too_long(e):
        return "문단이 너무 길어 임베딩 모델이 처리하지 못했습니다"
    if "차원" in str(e) or "응답 개수" in str(e):
        return "임베딩 모델 응답이 올바르지 않습니다 (모델 설정 확인)"
    return "임베딩 모델 오류"


def index_and_record(doc_id: int, ai: AIService, cfg: dict) -> int:
    """색인하고 결과(ok/failed)를 문서에 기록. 실패하면 IndexFailed (화면용 이유 포함)."""
    from . import jobs
    with jobs.using_document(doc_id):
        db.set_index_status(doc_id, "pending")
        try:
            n = index_document(doc_id, ai, cfg)
        except Exception as e:
            reason = friendly_error(e)
            db.set_index_status(doc_id, "failed", reason)
            log.warning("임베딩 색인 실패 document=%s: %s", doc_id, e)
            raise IndexFailed(str(e)[:300], message=f"유사 검색용 색인을 만들지 못했습니다: {reason}") from e
        db.set_index_status(doc_id, "ok")
        return n


def index_safely(doc_id: int, ai: AIService, cfg: dict) -> None:
    """요약 응답 후 백그라운드에서 실행 — 실패해도 요약 결과에는 영향 없음. 결과는 문서에 기록돼 목록에 보인다."""
    try:
        index_and_record(doc_id, ai, cfg)
    except IndexFailed:
        pass                                           # 이미 기록·로그 남김
    except Exception as e:                             # 기록 자체가 실패한 경우 (문서가 그새 삭제됨 등)
        log.warning("임베딩 색인 실패 document=%s: %s", doc_id, e)


def reindex(ai: AIService, cfg: dict, document_id: int | None = None) -> dict:
    """다시 색인. document_id 가 없으면 현재 모델로 색인이 없는 요약된 문서 모두 — 하나가 실패해도 다음 문서 계속."""
    if document_id is not None:
        if db.get_document(document_id) is None:
            raise NotFound(f"document {document_id}")
        todo = [document_id]
    else:
        todo = db.documents_without_chunks(ai.embed_model())
    ok, failed = [], []
    for d in todo:
        try:
            index_and_record(d, ai, cfg)
            ok.append(d)
        except IndexFailed as e:
            failed.append({"document_id": d, "error": e.message})
    return {"indexed": len(ok), "failed": failed, "model": ai.embed_model()}


def _file_identity(path: str, document_id: int) -> str:
    # 없거나 읽을 수 없는 원본은 다른 문서와 합치지 않는다.
    try:
        digest = hashlib.sha256()
        with Path(path).open("rb") as original:
            for block in iter(lambda: original.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return f"missing:{document_id}"


def _distinct_files(rows: list[dict], current: dict, top_k: int) -> list[tuple[int, float]]:
    seen = {_file_identity(current["stored_path"], current["id"])}
    result = []
    for row in rows:
        if row["document_id"] == current["id"]:
            continue
        identity = _file_identity(row["stored_path"], row["document_id"])
        if identity in seen:
            continue
        seen.add(identity)
        result.append((row["document_id"], round(float(row["score"]), 4)))
        if len(result) >= top_k:
            break
    return result


def similar(ai: AIService, cfg: dict, q: str | None = None, document_id: int | None = None,
            top_k: int | None = None) -> tuple[list[tuple[int, float]], int]:
    """[(document_id, score)] 유사도 높은 순, 색인된 문서 수."""
    top_k = top_k or config.settings(cfg).search.top_k
    model = ai.embed_model()
    indexed = db.indexed_count(model)
    if document_id is not None:
        current = db.get_document(document_id)
        if current is None:
            raise NotFound(f"document {document_id}")
        qv = db.document_centroid(document_id, model)
        if qv is None:                                  # 아직 색인 전이면 지금 만든다 (실패하면 IndexFailed — '요약 실패' 가 아님)
            index_and_record(document_id, ai, cfg)
            qv = db.document_centroid(document_id, model)
            indexed = db.indexed_count(model)
        if qv is None:
            return [], indexed
        return _distinct_files(db.ranked_document_files(qv, model), current, top_k), indexed
    else:
        if indexed == 0:
            return [], 0
        qv = np.asarray(execution.compute("embed", cfg, ai, ([q or ""],), None)[0][0], dtype=np.float32)
    ranked = db.nearest_documents(qv, model, top_k, exclude=document_id)
    return [(d, round(s, 4)) for d, s in ranked], indexed
