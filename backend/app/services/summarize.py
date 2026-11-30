"""키워드 분류 + 요약 (FR-05, FR-06).

- 출력: 개요(2~3문장) · 핵심 내용(제목+설명 목록) · 결론, 키워드[{word, category}]
- 긴 문서(> summary.chunk_chars)는 조각마다 메모를 만든 뒤(map), 메모를 합쳐 최종 요약(reduce)
- 키워드의 원문 위치(페이지)는 LLM 이 아니라 백엔드가 원문에서 직접 찾는다 (정확성)
- LLM 응답은 JSON 스키마로 강제하고, 그래도 깨지면 한 번 더 요청한다
"""
from __future__ import annotations

import json
import logging
import re
import time

from ..errors import AIFailed
from .ai import AIService

log = logging.getLogger("pdfbrief.summary")

SYSTEM = ("당신은 한국어 문서를 정확하게 요약하는 비서입니다. 문서에 없는 내용은 절대 만들지 않습니다. "
          "항상 한국어로 답합니다.")

SCHEMA = {
    "type": "object",
    "properties": {
        "overview": {"type": "string"},
        "key_points": {"type": "array", "items": {
            "type": "object",
            "properties": {"title": {"type": "string"}, "description": {"type": "string"}},
            "required": ["title", "description"], "additionalProperties": False}},
        "conclusion": {"type": "string"},
        "keywords": {"type": "array", "items": {
            "type": "object",
            "properties": {"word": {"type": "string"}, "category": {"type": "string"}},
            "required": ["word", "category"], "additionalProperties": False}},
    },
    "required": ["overview", "key_points", "conclusion", "keywords"],
    "additionalProperties": False,
}

FINAL_PROMPT = """아래 [문서]를 읽고 JSON 으로 답하라.

- overview: 문서 전체를 2~3문장으로 요약
- key_points: 핵심 내용 {n_points}개. 각 항목은 title(짧은 제목)과 description(1~2문장 설명)
- conclusion: 시사점 또는 결론 1~2문장
- keywords: 문서의 핵심 키워드 {n_kw}개. word 는 문서에 실제로 나오는 표현 그대로(조사 제외),
  category 는 키워드를 묶는 주제 분류명(2~4종류, 예: 법령·제도, 대상, 지원 방법)

[문서]
{text}
"""

CHUNK_PROMPT = """아래는 긴 문서의 일부({where})이다. 이 부분의 핵심 내용을 한국어로 5줄 이내의 목록(- 로 시작)으로 정리하라.
수치·고유명사·용어는 원문 표현 그대로 쓴다.

[문서]
{text}
"""


def _parse(raw: str) -> dict:
    raw = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.S).strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.M).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            return json.loads(m.group(0))
        raise


def _clean(d: dict) -> dict:
    def s(x):
        return re.sub(r"\s+", " ", str(x or "")).strip()
    points = [{"title": s(p.get("title")), "description": s(p.get("description"))}
              for p in d.get("key_points") or [] if isinstance(p, dict) and (p.get("title") or p.get("description"))]
    seen, kws = set(), []
    for k in d.get("keywords") or []:
        if not isinstance(k, dict):
            continue
        w = s(k.get("word")).strip("\"'·,.")
        if w and w.lower() not in seen:
            seen.add(w.lower())
            kws.append({"word": w, "category": s(k.get("category")) or "기타"})
    if not s(d.get("overview")) or not points:
        raise ValueError("요약 필드가 비어 있음")
    return {"overview": s(d.get("overview")), "key_points": points, "conclusion": s(d.get("conclusion")),
            "keywords": kws}


def _squash(t: str) -> str:
    return re.sub(r"\s+", "", t).lower()


def find_pages(word: str, pages: list[dict]) -> list[int]:
    """키워드가 나오는 페이지 번호 (공백·대소문자 무시)."""
    w = _squash(word)
    return [p["page_no"] for p in pages if w and w in _squash(p["text"])]


def split_chunks(pages: list[dict], size: int) -> list[tuple[str, str]]:
    """페이지 경계를 살려 size 글자 안팎으로 묶는다 → [(위치 설명, 텍스트)]."""
    out, buf, first, last = [], [], None, None
    for p in pages:
        t = p["text"].strip()
        if not t:
            continue
        if buf and sum(len(x) for x in buf) + len(t) > size:
            out.append((f"p.{first}~{last}" if first != last else f"p.{first}", "\n".join(buf)))
            buf, first = [], None
        if first is None:
            first = p["page_no"]
        last = p["page_no"]
        # 한 페이지가 size 보다 길면 잘라서 넣는다
        while len(t) > size:
            out.append((f"p.{p['page_no']}", t[:size]))
            t = t[size:]
        buf.append(t)
    if buf:
        out.append((f"p.{first}~{last}" if first != last else f"p.{first}", "\n".join(buf)))
    return out


def summarize(pages: list[dict], llm: str, ai: AIService, cfg: dict, report=lambda **state: None) -> tuple[dict, list[dict], str, float]:
    """(summary{overview,key_points,conclusion}, keywords[{word,category,pages}], 모델명, 소요 초)."""
    sc = cfg.get("summary", {})
    t0 = time.perf_counter()
    full = "\n\n".join(f"[p.{p['page_no']}]\n{p['text']}" for p in pages if p["text"].strip())
    full = full[: int(sc.get("max_chars", 60000))]
    chunk_chars = int(sc.get("chunk_chars", 6000))

    if len(full) > chunk_chars:                                   # map → reduce (FR-06)
        notes = []
        for where, text in split_chunks(pages, chunk_chars):
            report(phase="chunk_summary", pages=where, total=len(pages))
            out, _ = ai.chat(llm, SYSTEM, CHUNK_PROMPT.format(where=where, text=text))
            notes.append(f"({where})\n{out.strip()}")
        source = "다음은 긴 문서를 부분별로 정리한 메모이다.\n\n" + "\n\n".join(notes)
    else:
        source = full

    report(phase="final_summary", total=len(pages))
    prompt = FINAL_PROMPT.format(n_points=sc.get("key_points", "3~5"), n_kw=sc.get("keywords", "5~10"), text=source)
    last_err, model = None, ""
    for attempt in range(2):
        raw, model = ai.chat(llm, SYSTEM, prompt if attempt == 0 else prompt + "\n\n반드시 JSON 객체 하나만 출력하라.",
                             schema=SCHEMA)
        try:
            data = _clean(_parse(raw))
            break
        except (ValueError, json.JSONDecodeError) as e:
            last_err = e
            log.warning("요약 JSON 파싱 실패(%d회): %s / 응답 앞부분: %r", attempt + 1, e, raw[:200])
    else:
        raise AIFailed(f"LLM 응답을 해석하지 못함: {last_err}")

    keywords = [{**k, "pages": find_pages(k["word"], pages)} for k in data.pop("keywords")]
    return data, keywords, model, time.perf_counter() - t0
