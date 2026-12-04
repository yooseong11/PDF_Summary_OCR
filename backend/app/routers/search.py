"""IF-06 유사 문서 검색 + 색인 관리."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from .. import db
from ..deps import get_ai, get_cfg
from ..errors import AppError
from ..schemas import ReindexResponse, SimilarItem, SimilarResponse
from ..services import jobs, search

router = APIRouter(prefix="/api/search", tags=["search"])


@router.get("/similar", response_model=SimilarResponse, summary="IF-06 임베딩 유사 문서 검색")
def similar(q: str | None = None, document_id: int | None = None,
            top_k: int | None = Query(None, ge=1, le=50),
            ai=Depends(get_ai), cfg: dict = Depends(get_cfg)):
    if not (q and q.strip()) and document_id is None:
        raise AppError("q 또는 document_id 필요", message="검색할 문장을 입력해 주세요.")
    ranked, indexed = jobs.run_exclusive(lambda: search.similar(ai, cfg, q=q, document_id=document_id, top_k=top_k))
    ids = [d for d, _ in ranked]
    docs, kws = db.documents_by_ids(ids), db.keywords_for(ids)
    items = [SimilarItem(document_id=d, file_name=docs[d]["file_name"], created_at=docs[d]["created_at"],
                         keywords=kws.get(d, []), score=s)
             for d, s in ranked if d in docs]
    counts = db.index_counts(ai.embed_model())
    return SimilarResponse(items=items, indexed_documents=indexed,
                           summarized_documents=counts["summarized"], failed_documents=counts["failed"])


@router.post("/reindex", response_model=ReindexResponse,
             summary="다시 색인 — document_id 가 있으면 그 문서만, 없으면 색인이 없는 요약된 문서 모두 (하나가 실패해도 계속)")
def reindex(document_id: int | None = None, ai=Depends(get_ai), cfg: dict = Depends(get_cfg)):
    return jobs.run_exclusive(lambda: search.reindex(ai, cfg, document_id))
