"""v0.26 유사 검색 색인 실패를 드러내기: 긴 청크 나눠 다시, 묶음 실패 시 하나씩, 문서별 색인 상태, 다시 색인."""
from __future__ import annotations

import psycopg
import pytest

from app.errors import AIFailed, AIUnavailable
from app.services import search
from app.services.ai import FakeAI
from conftest import TEST_DB, upload

LIMIT = 50                                                     # 가짜 임베딩 서버의 입력 한도 (글자)
TOO_LONG = "input (565 tokens) is too large to process. increase the physical batch size (current batch size: 512)"


class LimitedAI(FakeAI):
    """실제 llama-server 처럼 입력 하나라도 한도를 넘으면 그 요청 전체를 거절."""
    def __init__(self, limit: int = LIMIT):
        super().__init__()
        self.limit, self.calls = limit, []

    def embed(self, texts):
        self.calls.append(list(texts))
        if any(len(t) > self.limit for t in texts):
            raise AIFailed(f"bge-m3:Q8_0 embed 실패: 서버 오류 500: {TOO_LONG}")
        return super().embed(texts)


def _pages(*texts):
    return [{"page_no": i + 1, "text": t, "source": "text_layer", "blocks": None} for i, t in enumerate(texts)]


def _run(monkeypatch, ai, pages, chunk_chars=120):
    saved = []
    monkeypatch.setattr(search.db, "get_pages", lambda _: pages)
    monkeypatch.setattr(search.db, "save_chunks", lambda doc, chunks, model: saved.extend(chunks))
    n = search.index_document(1, ai, {"search": {"chunk_chars": chunk_chars}})
    return n, saved


# ---------------------------------------------------------------- 나누기·하나씩
def test_halves_cut_near_middle_on_space():
    a, b = search._halves("가나다 라마바 사아자 차카타")
    assert a and b and a + " " + b == "가나다 라마바 사아자 차카타"
    assert search._halves("x" * 10) == ("x" * 5, "x" * 5)         # 경계가 없으면 정확히 반


def test_too_long_chunk_is_split_and_retried(monkeypatch):
    ai = LimitedAI()
    long_para = " ".join(f"단어{i}" for i in range(40))            # 약 200자 문단 하나
    n, saved = _run(monkeypatch, ai, _pages(long_para), chunk_chars=300)
    assert n == len(saved) > 1                                    # 1개 청크 → 여러 개로 나뉘어 모두 저장
    assert all(len(c["text"]) <= LIMIT for c in saved)
    assert "".join(c["text"].replace(" ", "") for c in saved) == long_para.replace(" ", "")   # 내용 손실 없음


def test_batch_failure_falls_back_one_by_one(monkeypatch):
    ai = LimitedAI()
    pages = _pages("짧은 문단 하나", "가" * 120, "짧은 문단 셋")      # 가운데만 한도 초과
    n, saved = _run(monkeypatch, ai, pages)
    assert len(ai.calls[0]) == 3                                  # 처음엔 묶어서 → 거절
    assert [c["page_no"] for c in saved].count(1) == 1 and [c["page_no"] for c in saved].count(3) == 1
    assert [c["page_no"] for c in saved].count(2) >= 3            # 긴 청크만 나뉨
    assert n == len(saved)


def test_unavailable_model_is_not_retried(monkeypatch):
    class Down(FakeAI):
        calls = 0

        def embed(self, texts):
            Down.calls += 1
            raise AIUnavailable("bge-m3: 모델 파일 없음")
    with pytest.raises(AIUnavailable):
        _run(monkeypatch, Down(), _pages("문단 하나", "문단 둘"))
    assert Down.calls == 1                                         # 나눠 보내도 소용없으니 바로 실패


def test_other_errors_on_single_chunk_still_fail(monkeypatch):
    class Broken(FakeAI):
        def embed(self, texts):
            raise AIFailed("서버 오류 500: unknown")
    with pytest.raises(AIFailed):
        _run(monkeypatch, Broken(), _pages("문단"))


def test_friendly_errors():
    assert "너무 길어" in search.friendly_error(AIFailed(TOO_LONG))
    assert "쓸 수 없습니다" in search.friendly_error(AIUnavailable("x"))
    assert search.friendly_error(AIFailed("unknown")) == "임베딩 모델 오류"


# ---------------------------------------------------------------- 상태 기록·화면 노출 (DB)
class SwitchAI(FakeAI):
    """fail 이 켜져 있으면 임베딩이 실패 (서버 오류)."""
    def __init__(self):
        super().__init__()
        self.fail = False

    def embed(self, texts):
        if self.fail:
            raise AIFailed("bge-m3:Q8_0 embed 실패: 서버 오류 500: boom")
        return super().embed(texts)


def _row(c, doc):
    return next(i for i in c.get("/api/documents").json()["items"] if i["document_id"] == doc)


def test_failed_index_is_visible_and_reindex_recovers(make_client, digital_pdf):
    ai = SwitchAI()
    with make_client(ai=ai) as c:
        doc = upload(c, digital_pdf, "r.pdf").json()["document_id"]
        assert _row(c, doc)["index_status"] is None                 # 요약 전 = 검색 대상 아님 (표시 없음)
        ai.fail = True
        assert c.post(f"/api/documents/{doc}/summary", json={}).status_code == 200   # 요약은 성공 (색인은 뒤에서 실패)
        row = _row(c, doc)
        assert row["index_status"] == "failed" and row["index_error"] == "임베딩 모델 오류"
        sim = c.get("/api/search/similar", params={"q": "문서"}).json()
        assert (sim["indexed_documents"], sim["summarized_documents"], sim["failed_documents"]) == (0, 1, 1)

        ai.fail = False
        r = c.post("/api/search/reindex", params={"document_id": doc}).json()
        assert r["indexed"] == 1 and r["failed"] == []
        row = _row(c, doc)
        assert row["index_status"] == "ok" and row["index_error"] is None
        sim = c.get("/api/search/similar", params={"q": "문서"}).json()
        assert (sim["indexed_documents"], sim["failed_documents"]) == (1, 0)


def test_missing_index_shown_for_old_failures(client, digital_pdf):
    """v0.26 이전에 실패한 문서(상태 기록 없음, 청크 없음)는 '색인 없음' 으로 보인다."""
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    client.post(f"/api/documents/{doc}/summary", json={})
    with psycopg.connect(TEST_DB) as con:
        con.execute("DELETE FROM chunks WHERE document_id = %s", (doc,))
        con.execute("UPDATE documents SET index_status = NULL WHERE id = %s", (doc,))
    assert _row(client, doc)["index_status"] == "missing"
    assert client.post("/api/search/reindex").json()["indexed"] == 1    # 전체 다시 색인이 집어 감
    assert _row(client, doc)["index_status"] == "ok"


class FirstDocDown(FakeAI):
    def __init__(self):
        super().__init__()
        self.down = True

    def embed(self, texts):
        if self.down:
            self.down = False                                    # 첫 문서만 실패 (나눠 보내지 않는 오류)
            raise AIUnavailable("잠깐 꺼짐")
        return super().embed(texts)


def test_reindex_all_continues_after_failure(make_client, digital_pdf):
    ai = FirstDocDown()
    with make_client(ai=ai) as c:
        a = upload(c, digital_pdf, "a.pdf").json()["document_id"]
        b = upload(c, digital_pdf, "b.pdf").json()["document_id"]
        ai.down = False
        for d in (a, b):
            c.post(f"/api/documents/{d}/summary", json={})
        with psycopg.connect(TEST_DB) as con:
            con.execute("DELETE FROM chunks")
        ai.down = True
        r = c.post("/api/search/reindex").json()
        assert r["indexed"] == 1 and [f["document_id"] for f in r["failed"]] == [a]   # 예전엔 첫 실패에서 중단
        assert "쓸 수 없습니다" in r["failed"][0]["error"]
        assert _row(c, a)["index_status"] == "failed" and _row(c, b)["index_status"] == "ok"


def test_document_similar_failure_is_not_summary_failure(make_client, digital_pdf):
    ai = SwitchAI()
    with make_client(ai=ai) as c:
        doc = upload(c, digital_pdf, "r.pdf").json()["document_id"]
        c.post(f"/api/documents/{doc}/summary", json={})
        with psycopg.connect(TEST_DB) as con:
            con.execute("DELETE FROM chunks")
        ai.fail = True
        r = c.get("/api/search/similar", params={"document_id": doc})
        err = r.json()["error"]
        assert r.status_code == 502 and err["code"] == "INDEX_FAILED" and err["msg_id"] is None
        assert "유사 검색용 색인" in err["message"] and "요약에 실패" not in err["message"]


def test_reindex_unknown_document_404(client):
    assert client.post("/api/search/reindex", params={"document_id": 999}).status_code == 404
