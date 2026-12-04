"""API 전 구간 테스트 (IF-01 ~ IF-06, FR·MSG 대응)."""
from __future__ import annotations

import json

import pymupdf

from app.services.ai import FakeAI
from conftest import upload


# ------------------------------------------------------------- IF-01 업로드·추출
def test_upload_digital_pdf_uses_text_layer(client, digital_pdf):
    r = upload(client, digital_pdf, "사내 보고서.pdf")
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["page_count"] == 2 and j["ocr_used"] is False and j["ocr_pages"] == []
    detail = client.get(f"/api/documents/{j['document_id']}").json()
    assert "디지털화" in detail["text"] and detail["pages"][0]["source"] == "text_layer"


def test_upload_scanned_pdf_uses_ocr_and_strips_layout_tags(client, scanned_pdf):
    j = upload(client, scanned_pdf, "scan.pdf").json()
    assert j["ocr_used"] is True and j["ocr_pages"] == [1, 2]
    text = client.get(f"/api/documents/{j['document_id']}").json()["text"]
    assert "가짜 OCR" in text and "<BLOCK>" not in text and "[10, 10" not in text


def test_upload_image(client, scan_png):
    j = upload(client, scan_png, "photo.jpg").json()
    assert j["page_count"] == 1 and j["ocr_used"] is True


def test_reject_wrong_extension(client):
    r = upload(client, b"hello", "note.txt")
    assert r.status_code == 415 and r.json()["error"]["msg_id"] == "MSG-01"


def test_reject_renamed_file_by_signature(client):
    r = upload(client, b"just text, not a pdf at all", "fake.pdf")          # NFR-06
    assert r.status_code == 415 and r.json()["error"]["msg_id"] == "MSG-01"


def test_reject_too_large(make_client, digital_pdf):
    with make_client(patch={"upload": {"max_mb": 0.001}}) as c:
        r = upload(c, digital_pdf, "big.pdf")
    assert r.status_code == 413 and r.json()["error"]["msg_id"] == "MSG-02"


def test_broken_pdf_is_extract_failure(client):
    r = upload(client, b"%PDF-1.7\n garbage garbage", "broken.pdf")
    assert r.status_code == 422 and r.json()["error"]["msg_id"] == "MSG-03"


# ------------------------------------------------------------- IF-02 요약
def test_summary_structure_and_keyword_pages(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    r = client.post(f"/api/documents/{doc}/summary", json={"llm": "local"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["summary"]["overview"] and len(j["summary"]["key_points"]) >= 1 and "conclusion" in j["summary"]
    assert j["keywords"] and all({"word", "category", "pages"} <= set(k) for k in j["keywords"])
    assert any(k["pages"] for k in j["keywords"]), "키워드 페이지 위치가 계산돼야 함"
    detail = client.get(f"/api/documents/{doc}").json()                       # FR-12 저장 확인
    assert detail["summary"] == j["summary"] and detail["llm"] == "local"


def test_summary_accepts_ollama_alias(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    assert client.post(f"/api/documents/{doc}/summary", json={"llm": "ollama"}).json()["llm"] == "local"


def test_summary_rejects_openai(client, digital_pdf):              # v0.16: ChatGPT 제거
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    assert client.post(f"/api/documents/{doc}/summary", json={"llm": "openai"}).status_code == 422


def test_summary_404(client):
    r = client.post("/api/documents/999/summary", json={})
    assert r.status_code == 404


class CountingAI(FakeAI):
    def __init__(self):
        self.calls = []

    def chat(self, llm, system, prompt, schema=None, on_text=None):
        self.calls.append(bool(schema))
        return super().chat(llm, system, prompt, schema, on_text=on_text)


def test_long_document_is_summarized_in_chunks(make_client, digital_pdf):       # FR-06
    ai = CountingAI()
    with make_client(ai=ai, patch={"summary": {"chunk_chars": 200}}) as c:
        doc = upload(c, digital_pdf, "r.pdf").json()["document_id"]
        assert c.post(f"/api/documents/{doc}/summary", json={}).status_code == 200
    assert ai.calls.count(False) >= 2 and ai.calls[-1] is True, ai.calls      # 조각 메모 여러 번 → 마지막 JSON


def test_summary_stream_reports_notes_then_final(make_client, digital_pdf):
    with make_client(patch={"summary": {"chunk_chars": 200}}) as c:
        doc = upload(c, digital_pdf, "r.pdf").json()["document_id"]
        r = c.post(f"/api/documents/{doc}/summary?stream=1", json={})
    assert r.status_code == 200, r.text
    lines = [json.loads(ln) for ln in r.text.strip().split("\n")]
    assert lines[-1]["done"] is True and lines[-1]["result"]["summary"]["overview"]
    steps = [(e["step"], e["page"], e["pages"]) for e in lines[:-1]]
    notes = [x for x in steps if x[0] == "note"]
    assert len(notes) >= 2 and notes[0][1] == 1 and steps[-1] == ("final", 0, 0), steps
    draft = "".join(e.get("delta", "") for e in lines[:-1])          # 최종 요약 JSON 이 조각으로 흘러옴
    assert json.loads(draft)["overview"]                              # 정리(_clean) 전 원문이라 결과와 글자는 다를 수 있음


def test_section_summary_mode(make_client, digital_pdf):
    """요약 방식 '구간별': 구간마다 요약 + 전체 요약. 상세·다운로드에도 남는다."""
    ai = CountingAI()
    with make_client(ai=ai, patch={"summary": {"sections": {"min_chars": 100}}}) as c:
        doc = upload(c, digital_pdf, "r.pdf").json()["document_id"]
        r = c.post(f"/api/documents/{doc}/summary", json={"mode": "sections"})
        assert r.status_code == 200, r.text
        s = r.json()["summary"]
        assert s["mode"] == "sections" and len(s["sections"]) >= 2, s
        assert all(x["title"] and x["summary"] and x["page_from"] <= x["page_to"] for x in s["sections"])
        assert ai.calls.count(True) == len(s["sections"]) + 1         # 구간마다 1번 + 전체 1번
        assert c.get(f"/api/documents/{doc}").json()["summary"] == s
        txt = c.get(f"/api/documents/{doc}/download?format=txt").content.decode("utf-8-sig")
        assert "■ 구간별 요약" in txt and s["sections"][0]["title"] in txt
        assert c.get(f"/api/documents/{doc}/download?format=pdf").status_code == 200
        # 기본 방식으로 다시 요약해도 구간별 결과는 따로 남는다 (v0.22)
        d = c.post(f"/api/documents/{doc}/summary", json={}).json()["summary"]
        assert d["mode"] == "default" and d["sections"] == []
        assert c.get(f"/api/documents/{doc}", params={"mode": "sections"}).json()["summary"] == s


def test_section_mode_on_short_document_gives_overall_only(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]          # 기본 min_chars 1500 → 나누지 않음
    s = client.post(f"/api/documents/{doc}/summary", json={"mode": "sections"}).json()["summary"]
    assert s["mode"] == "sections" and s["sections"] == [] and s["overview"]
    assert client.post(f"/api/documents/{doc}/summary", json={"mode": "chapter"}).status_code == 422


class BrokenOnceAI(FakeAI):
    def __init__(self):
        self.n = 0

    def chat(self, llm, system, prompt, schema=None, on_text=None):
        self.n += 1
        if self.n == 1:
            return "죄송합니다, JSON 이 아닙니다", "fake-llm"
        return super().chat(llm, system, prompt, schema, on_text=on_text)


def test_summary_retries_when_json_broken(make_client, digital_pdf):
    with make_client(ai=BrokenOnceAI()) as c:
        doc = upload(c, digital_pdf, "r.pdf").json()["document_id"]
        assert c.post(f"/api/documents/{doc}/summary", json={}).status_code == 200


class CtxOverflowAI(FakeAI):
    """최종 요약이 ctx 를 넘으면 한 번 실패했다가, 잘린 재시도는 통과 (긴 문서 폴백)."""
    def __init__(self):
        self.final_calls = 0

    def chat(self, llm, system, prompt, schema=None, on_text=None):
        if schema is not None and "통합해" in prompt:
            self.final_calls += 1
            if self.final_calls == 1:
                from app.errors import AIFailed
                raise AIFailed("server error 400: request exceeds the available context size (8192 tokens)")
        return super().chat(llm, system, prompt, schema, on_text=on_text)


def test_summary_retries_truncated_on_context_overflow(make_client, digital_pdf):
    ai = CtxOverflowAI()
    with make_client(ai=ai) as c:
        doc = upload(c, digital_pdf, "r.pdf").json()["document_id"]
        r = c.post(f"/api/documents/{doc}/summary", json={})
    assert r.status_code == 200, r.text
    assert ai.final_calls == 2 and r.json()["summary"]["overview"]


class FailingAI(FakeAI):
    def __init__(self, exc):
        self.exc = exc

    def chat(self, *a, **k):
        raise self.exc


def test_ai_failure_maps_to_msg04(make_client, digital_pdf):
    from app.errors import AIFailed, AITimeout
    for exc, status in ((AIFailed("down"), 502), (AITimeout("slow"), 504)):
        with make_client(ai=FailingAI(exc)) as c:
            doc = upload(c, digital_pdf, "r.pdf").json()["document_id"]
            r = c.post(f"/api/documents/{doc}/summary", json={})
        assert r.status_code == status and r.json()["error"]["msg_id"] == "MSG-04"


# ------------------------------------------------------------- IF-03 목록·검색
def _seed(client, digital_pdf, scanned_pdf):
    a = upload(client, digital_pdf, "디지털화 계획.pdf").json()["document_id"]
    b = upload(client, scanned_pdf, "스캔본.pdf").json()["document_id"]
    for d in (a, b):
        client.post(f"/api/documents/{d}/summary", json={})
    return a, b


def test_list_newest_first_and_search(client, digital_pdf, scanned_pdf):
    a, b = _seed(client, digital_pdf, scanned_pdf)
    j = client.get("/api/documents").json()
    assert [i["document_id"] for i in j["items"]] == [b, a] and j["total"] == 2 and j["page_size"] == 10
    assert [i["document_id"] for i in client.get("/api/documents", params={"q": "계획"}).json()["items"]] == [a]
    kw = client.get(f"/api/documents/{a}").json()["keywords"][0]["word"]
    assert a in [i["document_id"] for i in client.get("/api/documents", params={"q": kw}).json()["items"]]
    assert client.get("/api/documents", params={"q": "없는단어xyz"}).json()["items"] == []


def test_list_pagination(make_client, digital_pdf):
    with make_client(patch={"search": {"page_size": 2}}) as c:
        for i in range(5):
            upload(c, digital_pdf, f"d{i}.pdf")
        p3 = c.get("/api/documents", params={"page": 3}).json()
    assert p3["total"] == 5 and len(p3["items"]) == 1


# ------------------------------------------------------------- IF-05 다운로드
def test_download_txt_and_pdf(client, digital_pdf):
    doc = upload(client, digital_pdf, "사내 보고서.pdf").json()["document_id"]
    s = client.post(f"/api/documents/{doc}/summary", json={}).json()
    t = client.get(f"/api/documents/{doc}/download", params={"format": "txt"})
    assert t.status_code == 200 and "%EC%82%AC%EB%82%B4" in t.headers["content-disposition"]  # 사내 (UTF-8 파일명)
    assert "_summary.txt" in t.headers["content-disposition"]
    body = t.content.decode("utf-8-sig")
    assert "■ 개요" in body and s["summary"]["overview"][:10] in body and "■ 핵심 키워드" in body
    concl = s["summary"]["conclusion"]                                       # 결론: 소제목 없이 맺음 문단 (v0.19)
    assert "결론" not in body and concl and f"\n\n{concl}\n\n■ 핵심 키워드" in body
    p = client.get(f"/api/documents/{doc}/download", params={"format": "pdf"})
    assert p.status_code == 200 and p.content[:5] == b"%PDF-"
    with pymupdf.open(stream=p.content, filetype="pdf") as d:
        assert "개요" in "".join(pg.get_text() for pg in d)                    # 한글이 글자로 들어갔는지


def test_download_before_summary_is_error(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    r = client.get(f"/api/documents/{doc}/download")
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "SUMMARY_NOT_READY"          # 예전엔 코드 없는 BAD_REQUEST


def test_validation_error_has_common_shape(client):
    r = client.get("/api/documents/1/download", params={"format": "xlsx"})
    assert r.status_code == 422
    e = r.json()["error"]
    assert e["code"] == "VALIDATION" and e["msg_id"] is None and e["message"] and e["detail"]


def test_unhandled_error_is_internal_500(make_client, monkeypatch):
    from fastapi.testclient import TestClient
    with make_client() as c:
        def boom(*a, **k):
            raise RuntimeError("뜻밖의 오류")
        monkeypatch.setattr("app.db.list_documents", boom)
        r = TestClient(c.app, raise_server_exceptions=False).get("/api/documents")
    assert r.status_code == 500
    e = r.json()["error"]
    assert e["code"] == "INTERNAL" and e["message"] == "서버 내부 오류가 발생했습니다." and "뜻밖의 오류" in e["detail"]


def test_internal_error_truncates_detail():
    from app.errors import InternalError, InvalidRequest
    assert len(InternalError("x" * 1000).detail) == 300
    assert len(InvalidRequest("y" * 1000).detail) == 500
    assert InternalError("d").payload() == {"error": {"code": "INTERNAL", "msg_id": None,
                                                      "message": "서버 내부 오류가 발생했습니다.", "detail": "d"}}


def test_original_file(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    r = client.get(f"/api/documents/{doc}/file")
    assert r.status_code == 200 and r.content == digital_pdf


# ------------------------------------------------------------- IF-06 유사 문서
def test_similar_search(client, digital_pdf, scanned_pdf):
    a, b = _seed(client, digital_pdf, scanned_pdf)                            # 요약 후 백그라운드 색인
    j = client.get("/api/search/similar", params={"q": "문서 디지털화 추진 계획과 검색 시간 단축"}).json()
    assert j["indexed_documents"] == 2 and j["items"][0]["document_id"] == a
    assert all(0 <= i["score"] <= 1.0001 for i in j["items"])
    by_doc = client.get("/api/search/similar", params={"document_id": a}).json()
    assert [i["document_id"] for i in by_doc["items"]] == [b]                # 자기 자신 제외


def test_similar_requires_query(client):
    assert client.get("/api/search/similar").status_code == 400


def test_config_endpoint(client):
    j = client.get("/api/config").json()
    assert j["max_upload_mb"] == 20 and ".pdf" in j["allowed_exts"] and j["ai"]["mode"] == "fake"
    assert j["ai"]["llm"]["local"]["available"] is True


def test_fake_summary_uses_document_not_prompt(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    s = client.post(f"/api/documents/{doc}/summary", json={}).json()["summary"]
    assert "JSON" not in s["overview"] and "디지털화" in s["overview"] + json.dumps(s, ensure_ascii=False)


def test_too_many_pages_is_rejected_not_truncated(make_client, digital_pdf):     # DF-02
    with make_client(patch={"extract": {"max_pages": 1}}) as c:
        r = upload(c, digital_pdf, "두쪽.pdf")
        assert r.status_code == 413 and r.json()["error"]["code"] == "TOO_MANY_PAGES"
        assert "2쪽" in r.json()["error"]["message"] and "1쪽 이하" in r.json()["error"]["message"]
        assert c.get("/api/documents").json()["total"] == 0                     # 일부만 저장하지 않음
        assert c.get("/api/config").json()["max_pages"] == 1


def test_all_pages_extracted_under_limit(client):
    import pymupdf
    doc = pymupdf.open()
    for i in range(77):
        doc.new_page().insert_text((72, 72), f"page {i + 1} " + "text layer content long enough " * 2)
    j = upload(client, doc.tobytes(), "77쪽.pdf").json()
    assert j["page_count"] == 77
    assert client.get(f"/api/documents/{j['document_id']}").json()["pages"][-1]["page_no"] == 77


# --- v0.14: 블록 저장 · 진행 스트리밍 (ojh-sub 에서 가져옴) ---
def test_detail_keeps_ocr_blocks(client, scan_png):
    j = upload(client, scan_png, "photo.jpg").json()
    page = client.get(f"/api/documents/{j['document_id']}").json()["pages"][0]
    assert page["source"] == "ocr"
    types = [b["type"] for b in page["blocks"]]
    assert types[:2] == ["title", "text"] and all(b["bbox"] for b in page["blocks"])
    assert page["blocks"][0]["text"].startswith("스캔 문서")
    assert any(b["rescued"] for b in page["blocks"])              # 빈 그림 블록 → 그림 읽기(가짜 Surya) 결과


def test_upload_stream_reports_pages_and_final_result(client, scanned_pdf):
    r = client.post("/api/documents?stream=1", files={"file": ("scan.pdf", scanned_pdf, "application/octet-stream")})
    assert r.status_code == 200, r.text
    lines = [json.loads(ln) for ln in r.text.strip().split("\n")]
    assert lines[-1]["done"] is True and lines[-1]["result"]["page_count"] == 2
    steps = [(e.get("page"), e.get("pages"), e.get("step")) for e in lines[:-1]]
    assert (1, 2, "ocr") in steps and (2, 2, "ocr") in steps and any(s == "figures" for *_, s in steps)


def test_upload_stream_reports_error_as_final_line(client):
    r = client.post("/api/documents?stream=1",
                    files={"file": ("broken.pdf", b"%PDF-1.7\n garbage garbage", "application/octet-stream")})
    assert r.status_code == 200, r.text
    lines = [json.loads(ln) for ln in r.text.strip().split("\n")]
    assert lines[-1]["done"] is True and lines[-1]["error"]["msg_id"] == "MSG-03"


def test_upload_stream_validation_error_is_plain_response(client):
    """형식 오류는 스트림을 열기 전에 일반 오류 응답 (MSG-01)."""
    r = client.post("/api/documents?stream=1", files={"file": ("a.exe", b"MZ....", "application/octet-stream")})
    assert r.status_code == 415 and r.json()["error"]["msg_id"] == "MSG-01"
