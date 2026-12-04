"""문서 질문하기 (ADR 0006) — 가짜 AI."""
from __future__ import annotations

import json

import numpy as np
import pytest

from app import db
from app.services import ask
from app.services.ai import FakeAI

from app import config
from app.errors import AIFailed
from conftest import TEST_DB


def _doc(name: str, pages: dict[int, str]) -> int:
    return db.create_document(name, f"/nonexistent/{name}", 1, "pdf",
                              [{"page_no": n, "text": t, "source": "text_layer"} for n, t in pages.items()], None, 0.0)


def _cfg():
    return config.with_patch({"database": {"url": TEST_DB}, "ai": {"mode": "fake"}})


def _long_pages(n=12) -> dict[int, str]:
    return {i: f"{i}쪽 내용. " + (f"주제{i} 관련 설명 문장입니다. " * 40) for i in range(1, n + 1)}   # 쪽당 약 700자 → 전체 6000자 초과


def _index(doc_id: int, ai: FakeAI):
    chunks = [{"page_no": p["page_no"], "text": p["text"][:300]} for p in db.get_pages(doc_id)]
    vecs, model = ai.embed([c["text"] for c in chunks])
    db.save_chunks(doc_id, [{**c, "vector": v} for c, v in zip(chunks, vecs)], model)
    return chunks


class FailEmbedAI(FakeAI):
    def embed(self, texts):
        raise AIFailed("embed boom")


def test_short_document_uses_full_text_without_index(make_client):
    with make_client() as c:
        doc = _doc("short.pdf", {1: "예산 편성 지침 문서입니다. 집행 기준을 설명합니다.", 2: "부록 내용입니다."})
        r = c.post(f"/api/documents/{doc}/ask", json={"question": "예산 편성 지침이 뭐야?"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["mode"] == "full" and body["answer"]
        assert 1 in [x["page_no"] for x in body["citations"]]      # 답변이 인용한 쪽 (가짜 AI 는 원문을 되풀이함)
        assert db.chunks_for(doc, "fake-embed") == []                # 검색·색인 없이 전문으로 답함


def test_long_document_ignores_other_documents_chunks(make_client):
    ai = FakeAI()
    with make_client(ai=ai):
        for i in range(35):                                          # 다른 문서 35개를 색인 (HNSW 필터 문제 재현 조건)
            o = _doc(f"other{i}.pdf", {100 + i: f"다른 문서 {i} 의 내용 " * 30})
            _index(o, ai)
        target = _doc("long.pdf", _long_pages())
        chunks = _index(target, ai)
        assert len(db.chunks_for(target, "fake-embed")) == len(chunks)
        r = ask.run(target, "주제3 관련 설명", [], ai, _cfg())
        assert r["mode"] == "retrieved" and 1 <= len(r["citations"]) <= 5
        assert all(c["page_no"] <= 12 for c in r["citations"])      # 다른 문서(100쪽대) 조각이 섞이지 않음
        assert 3 in [c["page_no"] for c in r["citations"]]


def test_missing_index_is_built_on_the_fly(make_client):
    ai = FakeAI()
    with make_client(ai=ai):
        doc = _doc("long.pdf", _long_pages())
        assert db.chunks_for(doc, "fake-embed") == []
        r = ask.run(doc, "주제5", [], ai, _cfg())
        assert r["mode"] == "retrieved" and db.chunks_for(doc, "fake-embed")


def test_index_failure_falls_back_to_leading_pages(make_client):
    ai = FailEmbedAI()
    with make_client(ai=ai):
        doc = _doc("long.pdf", _long_pages())
        r = ask.run(doc, "주제1", [], ai, _cfg())
        assert r["mode"] == "partial" and r["note"] == ask.PARTIAL_NOTE and r["answer"]


def test_stream_sends_deltas_then_result(make_client):
    with make_client() as c:
        doc = _doc("short.pdf", {1: "예산 편성 지침 문서입니다. 집행 기준을 설명합니다. 다음 문장도 있습니다."})
        with c.stream("POST", f"/api/documents/{doc}/ask", params={"stream": 1}, json={"question": "예산"}) as r:
            events = [json.loads(line) for line in r.iter_lines() if line]
        assert events[-1]["done"] and events[-1]["result"]["mode"] == "full"
        deltas = [e for e in events[:-1] if e.get("step") == "answer"]
        assert deltas and all(isinstance(e["page"], int) for e in deltas)
        assert "".join(e["delta"] for e in deltas).strip() == events[-1]["result"]["answer"]


def test_unknown_document_and_empty_question(make_client):
    with make_client() as c:
        assert c.post("/api/documents/99999/ask", json={"question": "x"}).status_code == 404
        doc = _doc("s.pdf", {1: "내용입니다 충분히 긴 문장."})
        assert c.post(f"/api/documents/{doc}/ask", json={"question": ""}).status_code == 422


def test_lexical_pages_picks_overlapping_page():
    src = [{"page_no": 1, "text": "예산 편성 지침과 집행 기준"}, {"page_no": 2, "text": "전혀 다른 내용입니다 날씨"}]
    assert [s["page_no"] for s in ask._lexical_pages("예산 편성 기준이 뭐야", src)] == [1]
    assert ask._lexical_pages("zzzz", src) == []


def test_generate_answer_ranks_vectors_and_keeps_order():
    ai = FakeAI()
    texts = ["고양이 사료 급여량", "자동차 엔진 오일 교환", "고양이 건강 검진 주기", "주식 시장 동향"]
    vecs, _ = ai.embed(texts)
    src = [{"page_no": i + 1, "text": t} for i, t in enumerate(texts)]
    r = ask.generate_answer(ai, "local", "고양이 사료", [], src, vecs, 2)
    assert r["used"] == sorted(r["used"]) and len(r["used"]) == 2 and 0 in r["used"]


def test_generate_answer_without_vectors_uses_all_sources():
    src = [{"page_no": 1, "text": "첫 쪽 내용입니다 충분히 긴 문장입니다."}]
    r = ask.generate_answer(FakeAI(), "local", "무엇", [], src, None, 5)
    assert r["used"] == [0] and r["answer"]


def test_citations_dedupe_sort_and_pick_block():
    blocks = {1: ["표지 문구", "예산 편성 지침과 집행 기준"], 3: ["부록"]}
    c = ask._citations([{"page_no": 3, "text": "zz"}, {"page_no": 1, "text": "a\nb"}, {"page_no": 3, "text": "d"}],
                       blocks, "예산 편성 지침 알려줘", "예산")
    assert [x["page_no"] for x in c] == [1, 3] and c[0]["excerpt"] == "a b"
    assert c[0]["block_index"] == 1                       # 답변·질문과 겹치는 블록
    assert c[1]["block_index"] is None                    # 겹침이 없으면 쪽까지만


def test_refusal_answer_has_no_citations():
    assert ask._citations([{"page_no": 1, "text": "x"}], {}, "문서에서 찾을 수 없습니다.", "q") == []


class SpyAI(FakeAI):
    def __init__(self):
        self.prompts = []

    def chat(self, llm, system, prompt, schema=None, on_text=None):
        self.prompts.append(system + prompt)
        return super().chat(llm, system, prompt, schema, on_text)


def test_history_and_question_do_not_overflow_prompt_budget(make_client):
    ai = SpyAI()
    with make_client(ai=ai):
        doc = _doc("near.pdf", {1: "가나다라 " * 1475})                 # 약 5900자: 이력이 없으면 전문 경로
        history = [{"q": "이전 질문 " * 100, "a": "이전 답변 " * 1000} for _ in range(2)]   # 서버가 잘라야 함
        r = ask.run(doc, "질문 " * 50, history, ai, _cfg())
        assert r["answer"]
        assert len(ai.prompts[-1]) <= 6000 + 600                      # 예산 + 머리말(system·표지)


def test_partial_mode_truncates_first_oversized_page(make_client):
    ai = SpyAI()
    ai.embed = FailEmbedAI().embed
    with make_client(ai=ai):
        doc = _doc("huge.pdf", {1: "가나다라 " * 5000})                 # 첫 쪽만 2만자
        r = ask.run(doc, "질문", [], ai, _cfg())
        assert r["mode"] == "partial" and len(ai.prompts[-1]) <= 6000 + 600


def test_citation_links_to_block_in_page(make_client):
    with make_client() as c:
        text = "예산 편성 지침 문서입니다. 집행 기준을 설명합니다. 다음 문장도 있습니다."
        did = db.create_document("b.pdf", "/nonexistent/b.pdf", 1, "pdf", [{
            "page_no": 1, "text": "표지\n" + text, "source": "text_layer",
            "blocks": [{"type": "title", "text": "표지", "bbox": None}, {"type": "text", "text": text, "bbox": None}]}], None, 0.0)
        body = c.post(f"/api/documents/{did}/ask", json={"question": "예산 편성 지침"}).json()
        assert body["citations"] == [{"page_no": 1, "block_index": 1, "excerpt": body["citations"][0]["excerpt"]}]


def test_delete_is_rejected_while_asking(make_client):
    import threading
    from app.errors import DocumentBusy
    from app.services import documents

    started, release = threading.Event(), threading.Event()

    class SlowAI(FakeAI):
        def chat(self, llm, system, prompt, schema=None, on_text=None):
            started.set()
            assert release.wait(5)
            return super().chat(llm, system, prompt, schema, on_text)

    ai = SlowAI()
    with make_client(ai=ai):
        doc = _doc("busy.pdf", {1: "예산 편성 지침 문서입니다. 집행 기준을 설명합니다."})
        t = threading.Thread(target=lambda: ask.run(doc, "예산", [], ai, _cfg()))
        t.start()
        try:
            assert started.wait(5)
            with pytest.raises(DocumentBusy):
                documents.delete_result(doc, None, _cfg())
        finally:
            release.set()
            t.join(5)


@pytest.mark.parametrize("budget, expected", [
    (3, [{"page_no": 1, "text": "abc"}]),
    (5, [{"page_no": 1, "text": "abcd"}]),
    (6, [{"page_no": 1, "text": "abcd"}, {"page_no": 2, "text": "ef"}]),
])
def test_leading_pages_preserves_page_boundaries_and_input(budget, expected):
    pages = [{"page_no": 1, "text": "abcd"}, {"page_no": 2, "text": "ef"}]
    assert ask._leading_pages(pages, budget) == expected
    assert pages[0]["text"] == "abcd"


def test_source_selection_uses_full_text_at_budget_without_index(monkeypatch):
    def unexpected(*args):
        pytest.fail("전문 경로에서는 색인을 읽지 않아야 한다")

    monkeypatch.setattr(db, "chunks_for", unexpected)
    pages = [{"page_no": 1, "text": "abcd"}]
    assert ask._select_sources(1, pages, 4, FakeAI(), {}) == ("full", None, pages, None)


def test_source_selection_falls_back_when_indexing_fails(monkeypatch):
    from app.services import search

    def fail_index(*args):
        raise AIFailed("embed boom")

    monkeypatch.setattr(db, "chunks_for", lambda *args: [])
    monkeypatch.setattr(search, "index_and_record", fail_index)
    pages = [{"page_no": 1, "text": "abcdef"}]
    assert ask._select_sources(1, pages, 4, FakeAI(), {}) == (
        "partial", ask.PARTIAL_NOTE, [{"page_no": 1, "text": "abcd"}], None)
