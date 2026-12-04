"""문서 질문하기 — 열린 문서 하나를 근거로 답한다 (ADR 0006).

- 문서 글자 수가 예산(ask.full_text_chars) 이하면 검색 없이 전문을 근거로 쓴다 (임베딩 호출 없음, 색인 상태와 무관).
- 길면 그 문서의 청크를 기본키로 모두 읽어 질문 벡터와의 코사인 유사도로 상위 k 개를 고른다.
  (HNSW 인덱스 + 문서 필터는 결과가 k 개보다 적게 나올 수 있어 쓰지 않는다.)
- 색인이 없으면 그 자리에서 색인하고, 그것도 실패하면 앞쪽 쪽부터 예산만큼만 쓴다 (mode='partial').
- 근거 쪽은 모델 출력을 파싱하지 않고 서버가 정한다.
- 계산(질문 임베딩 + 답변 생성)은 execution 의 'ask' 연산으로 자식 프로세스에서 한다 (DB 는 부모에서만 읽는다).
"""
from __future__ import annotations

import logging
import re

import numpy as np

from .. import config, db
from ..errors import AppError, NotFound
from .ai import AIService
from . import execution
from .textutil import strip_block_markers

log = logging.getLogger("pdfbrief.ask")

SYSTEM = ("당신은 문서 질의응답 도우미입니다. 아래 [문서]에 적힌 내용만 근거로 한국어로 간결하게 답하세요. "
          "문서에서 답을 찾을 수 없으면 '문서에서 찾을 수 없습니다'라고 답하고 추측하지 마세요. "
          "[p.N] 은 문서의 쪽 번호 표시이며 답변에 그대로 적을 필요는 없습니다.")
EXCERPT_CHARS = 80
HISTORY_CLIP = 400                      # 이전 대화 한 칸(질문·답변)마다 프롬프트에 넣는 최대 글자 수
MIN_SOURCE_BUDGET = 1000                # 이전 대화·질문이 길어도 근거에는 이만큼은 남긴다
REFUSAL = "문서에서 찾을 수 없"          # SYSTEM 이 시킨 거절 문구 — 이 답에는 근거를 달지 않는다
PARTIAL_NOTE = "이 문서는 검색용 색인이 없어 앞부분만 참고해 답했습니다."


def _prompt(question: str, history: list[dict], sources: list[dict]) -> str:
    parts = []
    if history:
        parts.append("[이전 대화]\n" + "\n".join(f"Q: {h['q']}\nA: {h['a']}" for h in history))
    parts.append(f"[질문]\n{question}")
    # FakeAI 는 마지막 [문서] 표시 뒤만 문서로 읽는다 — 근거를 맨 끝에 둔다
    parts.append("[문서]\n" + "\n\n".join(f"[p.{s['page_no']}]\n{s['text']}" for s in sources))
    return "\n\n".join(parts)


def _bigrams(text: str) -> set[str]:
    t = re.sub(r"\s+", "", text)
    return {t[i:i + 2] for i in range(len(t) - 1)}


def _lexical_pages(question: str, sources: list[dict], n: int = 2) -> list[dict]:
    """임베딩 없이 근거 쪽 고르기: 질문과 글자 2-gram 이 가장 많이 겹치는 쪽 (겹침이 없으면 없음)."""
    q = _bigrams(question)
    scored = sorted(((len(q & _bigrams(s["text"])), s) for s in sources), key=lambda x: -x[0])
    return [s for score, s in scored[:n] if score > 0]


def generate_answer(ai: AIService, llm: str, question: str, history: list[dict], sources: list[dict],
                    vectors: list | None, top_k: int, on_text=None) -> dict:
    """자식 프로세스에서 실행: (vectors 가 있으면) 질문 임베딩으로 sources 중 top_k 를 고른 뒤 답을 생성한다.
    돌려주는 값: {answer, model, used: 쓴 sources 의 위치(원래 순서)}"""
    if vectors:
        qv, _ = ai.embed([question])
        q = np.asarray(qv[0], dtype=np.float32)
        m = np.asarray(vectors, dtype=np.float32)
        sims = m @ q / ((np.linalg.norm(m, axis=1) * np.linalg.norm(q)) + 1e-9)
        used = sorted(int(i) for i in np.argsort(-sims)[:top_k])
    else:
        used = list(range(len(sources)))
    chosen = [sources[i] for i in used]
    text, model = ai.chat(llm, SYSTEM, _prompt(question, history, chosen), on_text=on_text)
    return {"answer": text.strip(), "model": model, "used": used}


def _pick_block(blocks: list[str], *queries: str) -> int | None:
    """쪽 안에서 질문·답변과 글자 2-gram 이 가장 많이 겹치는 블록의 순서 (겹침이 없으면 None → 쪽까지만 연결)."""
    for q in queries:
        grams = _bigrams(q)
        best, best_score = None, 0
        for i, text in enumerate(blocks):
            score = len(grams & _bigrams(text))
            if score > best_score:
                best, best_score = i, score
        if best is not None:
            return best
    return None


def _citations(pages: list[dict], page_blocks: dict[int, list[str]], answer: str, question: str) -> list[dict]:
    """쪽마다 하나: {page_no, block_index(원문 블록 순서, 없으면 None), excerpt}. 모델 출력의 쪽 표시는 믿지 않는다."""
    if REFUSAL in answer:
        return []
    seen, out = set(), []
    for s in pages:
        if s["page_no"] in seen:
            continue
        seen.add(s["page_no"])
        block = _pick_block(page_blocks.get(s["page_no"], []), f"{question} {answer}", s["text"])
        out.append({"page_no": s["page_no"], "block_index": block,
                    "excerpt": s["text"].replace("\n", " ")[:EXCERPT_CHARS]})
    return sorted(out, key=lambda c: c["page_no"])


def _leading_pages(pages: list[dict], budget: int) -> list[dict]:
    """앞쪽 쪽부터 예산 안에 담되, 첫 쪽만 예산보다 길면 잘라 쓴다."""
    sources, total = [], 0
    for page in pages:
        if sources and total + len(page["text"]) > budget:
            break
        source = {**page, "text": page["text"][:budget - total]}
        sources.append(source)
        total += len(source["text"])
    return sources


def _select_sources(doc_id: int, pages: list[dict], budget: int, ai: AIService, cfg: dict) -> tuple[str, str | None, list[dict], list | None]:
    """전문 → 문서 내 검색 → 앞부분 순서로 근거 경로를 결정한다."""
    from . import search

    if sum(len(page["text"]) for page in pages) <= budget:
        return "full", None, pages, None

    model = ai.embed_model()
    chunks = db.chunks_for(doc_id, model)
    if not chunks:
        try:
            search.index_and_record(doc_id, ai, cfg)
            chunks = db.chunks_for(doc_id, model)
        except Exception as e:  # 색인 실패는 질문 실패가 아니다 — 앞부분만 쓰고 알린다
            log.warning("질문 중 색인 실패 document=%s: %s", doc_id, e)
    if chunks:
        sources = [{"page_no": chunk["page_no"], "text": chunk["text"]} for chunk in chunks]
        vectors = [chunk["embedding"] for chunk in chunks]
        return "retrieved", None, sources, vectors
    return "partial", PARTIAL_NOTE, _leading_pages(pages, budget), None


def run(doc_id: int, question: str, history: list[dict], ai: AIService, cfg: dict, on_progress=None) -> dict:
    """작업 큐 워커에서 호출한다. on_progress({'delta': 조각})."""
    from . import jobs
    s = config.settings(cfg)
    if db.get_document(doc_id) is None:
        raise NotFound(f"document {doc_id}")
    history = history[-s.ask.history_turns:] if s.ask.history_turns > 0 else []
    history = [{"q": h["q"][:HISTORY_CLIP], "a": h["a"][:HISTORY_CLIP]} for h in history]
    # 이전 대화·질문이 차지한 만큼 근거 예산을 줄인다 (요약과 같은 ctx 안에 들어가야 함)
    overhead = len(question) + sum(len(h["q"]) + len(h["a"]) for h in history)
    budget = max(MIN_SOURCE_BUDGET, s.ask.full_text_chars - overhead)
    with jobs.using_document(doc_id):
        raw = db.get_pages(doc_id)
        pages = [{"page_no": p["page_no"], "text": t} for p in raw if (t := strip_block_markers(p["text"]).strip())]
        page_blocks = {p["page_no"]: [(b.get("text") or "") for b in (p.get("blocks") or [])] for p in raw}
        if not pages:
            raise AppError("no text", message="이 문서에는 질문할 텍스트가 없습니다.")
        mode, note, sources, vectors = _select_sources(doc_id, pages, budget, ai, cfg)
        emit = (lambda ev: on_progress({"delta": ev["delta"]})) if on_progress else None
        result = execution.compute("ask", cfg, ai, ("local", question, history, sources, vectors, s.ask.top_k), emit)
        execution.check()
        used = [sources[i] for i in result["used"]] if mode == "retrieved" else _lexical_pages(
            f"{question} {result['answer']}", sources)       # 전문·부분 경로는 답변과 겹치는 쪽
        cites = _citations(used, page_blocks, result["answer"], question)
        return {"answer": result["answer"], "citations": cites, "mode": mode, "note": note, "model": result["model"]}
