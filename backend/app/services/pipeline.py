"""요약 파이프라인 한 벌: 쪽 읽기 → 요약 → 저장 → 임베딩 색인.

IF-02(동기·스트리밍)와 작업 큐(IF-06)가 같은 순서를 쓰도록 한 곳에 둔다.
'한 번에 한 파일'(D24)은 작업 큐의 워커가 보장한다 — 동기는 jobs.run_exclusive, 작업은 jobs.submit 으로
이 함수를 워커 안에서 부른다. 워커 밖에서 직접 부르면 다른 파일과 겹칠 수 있다.
"""
from __future__ import annotations

import logging
from collections.abc import Callable

from .. import db
from . import execution, search
from .ai import AIService

log = logging.getLogger("pdfbrief.pipeline")


def run_summary(doc_id: int, llm: str, mode: str, ai: AIService, cfg: dict,
                on_progress: Callable[[dict], None] | None = None) -> dict:
    """저장된 문서를 요약하고 결과를 저장·색인한 뒤 돌려준다.
    반환: {document_id, summary, keywords, llm, llm_model, elapsed_s} (SummaryResponse·작업 result 와 같은 모양).
    색인은 실패해도 요약 결과에 영향이 없다 (search.index_safely 가 기록만 남기고 삼킨다)."""
    pages = db.get_pages(doc_id)
    summary, keywords, model, took = execution.compute("summary", cfg, ai, (pages, llm, mode), on_progress)
    execution.check()
    db.save_summary(doc_id, summary, keywords, llm, model, round(took, 2))
    search.index_safely(doc_id, ai, cfg)        # 임베딩 색인도 점유 안에서 (다음 파일과 겹치지 않게)
    log.info("summary document=%s llm=%s mode=%s sections=%d model=%s keywords=%d elapsed=%.2fs",
             doc_id, llm, mode, len(summary["sections"]), model, len(keywords), took)
    return {"document_id": doc_id, "summary": summary, "keywords": keywords, "llm": llm,
            "llm_model": model, "elapsed_s": round(took, 2)}
