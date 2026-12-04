"""PDF 쪽 구조 분석 (pdf_layout) — 띄어쓰기 복원, 빈 쪽, 그림 영역 OCR, 깨진 텍스트 레이어."""
from __future__ import annotations

import io

import pymupdf
from PIL import Image, ImageDraw

from app.services import extract
from app.services.extract.text import pdf_layout
from app.services.ai import FakeAI

KO_FONT = "/System/Library/Fonts/AppleSDGothicNeo.ttc"
BODY = "본문 텍스트 레이어가 충분히 있는 쪽입니다. 그래프 설명이 이어집니다."


def _png(w: int, h: int, color=(40, 90, 200)) -> bytes:
    im = Image.new("RGB", (w, h), "white")
    ImageDraw.Draw(im).rectangle([10, 10, w - 10, h - 10], fill=color)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _page(doc, text=BODY):
    p = doc.new_page(width=595, height=842)
    if text:
        p.insert_textbox(pymupdf.Rect(50, 50, 545, 150), text, fontname="korea", fontsize=11)
    return p


def _plan(doc, i=0):
    st = pdf_layout.settings({}, image_ocr=True)
    return pdf_layout.plan_page(doc[i], pdf_layout.image_repeats(doc), st)


def test_spaces_restored_from_glyph_gaps():
    """rhwp 처럼 공백 문자 없이 글자를 좌표에 하나씩 찍은 PDF → 간격으로 띄어쓰기 복원."""
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_font(fontname="kr", fontfile=KO_FONT)
    x = 50
    for word in ["본", "자료는", "2025년", "기준"]:
        for ch in word:
            p.insert_text((x, 100), ch, fontname="kr", fontsize=13)
            x += 13 if ord(ch) > 127 else 7          # 단어 안: 글자 폭만큼
        x += 6                                       # 단어 사이: 약 6pt 간격 (rhwp 실측과 같은 크기)
    assert pdf_layout.page_text(p) == "본 자료는 2025년 기준"
    assert "본자료는" in p.get_text("text").replace("\n", "")   # 기본 추출은 띄어쓰기가 사라짐


def test_normal_pdf_spaces_not_doubled():
    doc = pymupdf.open()
    p = _page(doc, "띄어쓰기가 원래 있는 문장")
    assert pdf_layout.page_text(p) == "띄어쓰기가 원래 있는 문장"


def test_big_chart_image_is_ocr_region_but_logo_is_not():
    doc = pymupdf.open()
    p = _page(doc)
    p.insert_image(pymupdf.Rect(300, 200, 530, 330), stream=_png(430, 213))           # 그래프 (쪽의 ~6%)
    p.insert_image(pymupdf.Rect(60, 760, 120, 780), stream=_png(120, 40, (200, 0, 0)))  # 로고 (0.2%)
    plan = _plan(doc)
    assert plan.mode == "text" and len(plan.regions) == 1 and 200 <= plan.regions[0].y0 < 215   # 그래프만 (비율 유지로 y≈208)


def test_repeated_banner_skipped():
    doc = pymupdf.open()
    banner = _png(660, 40, (90, 90, 90))
    for _ in range(3):
        _page(doc).insert_image(pymupdf.Rect(57, 160, 539, 230), stream=banner)          # 3쪽에 반복
    assert _plan(doc).regions == []


def test_image_already_covered_by_text_is_skipped():
    doc = pymupdf.open()
    p = _page(doc)
    p.insert_image(pymupdf.Rect(50, 200, 545, 400), stream=_png(600, 240))
    p.insert_textbox(pymupdf.Rect(60, 210, 530, 390), "이미지 위에 이미 텍스트 레이어가 깔려 있는 경우 (OCR 된 스캔 PDF)",
                     fontname="korea", fontsize=12)
    assert _plan(doc).regions == []


def test_blank_page_is_not_ocr():
    doc = pymupdf.open()
    doc.new_page()
    plan = _plan(doc)
    assert plan.mode == "blank"


def test_image_only_page_is_full_page_ocr():
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_image(p.rect, stream=_png(600, 850))
    assert _plan(doc).mode == "ocr_page"


def test_broken_text_layer_goes_to_ocr():
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_font(fontname="kr", fontfile=KO_FONT)
    # 글꼴에 없는 글자는 \x00 으로 추출된다 (깨진 인코딩 PDF 와 같은 증상) — 20자 이상 중 10% 넘게 깨짐
    p.insert_text((50, 100), "정상 글자가 조금 섞인 문장 " + "\ue001\ue002\ue003\ue004\ue005\ufffd" * 3,
                  fontname="kr", fontsize=12)
    assert _plan(doc).mode == "ocr_page"


class CountingAI(FakeAI):
    def __init__(self):
        self.calls = 0          # OCR (Unlimited) 호출 수
        self.figs = 0           # 그림 읽기 (Surya) 호출 수

    def ocr(self, png):
        self.calls += 1
        return super().ocr(png)

    def figure(self, png):
        self.figs += 1
        return super().figure(png)


def test_extract_ocrs_only_regions_and_skips_blank():
    doc = pymupdf.open()
    _page(doc).insert_image(pymupdf.Rect(300, 200, 530, 330), stream=_png(430, 213))   # 1쪽: 글자 + 그래프
    doc.new_page()                                                                      # 2쪽: 빈 쪽
    _page(doc)                                                                          # 3쪽: 글자만
    ai = CountingAI()
    pages, ocr_model, _, _ = extract.extract(doc.tobytes(), "pdf", ai, {}, image_ocr=True)
    assert ai.calls == 0 and ai.figs == 1 and ocr_model == "fake-figure"     # 그래프 영역은 그림 읽기 모델로
    p1 = pages[0]
    assert p1["source"] == "text_layer" and p1["ocr_regions"] == 1
    assert "[표]\n| 항목 | 값 |" in p1["text"] and "| 항목 A | 10 |" in p1["text"]         # Surya 표 → 마크다운 표 블록
    kinds = [(b["type"], b.get("rescued", False)) for b in p1["blocks"]]
    assert kinds[0] == ("text", False) and ("table", True) in kinds                    # 본문 뒤에 그래프 자리
    assert pages[1]["blank"] and pages[1]["text"] == "" and pages[1]["blocks"] is None
    assert "[표]" not in pages[2]["text"] and pages[2]["text"].startswith("[본문] 본문 텍스트")


def test_image_ocr_can_be_turned_off():
    doc = pymupdf.open()
    _page(doc).insert_image(pymupdf.Rect(300, 200, 530, 330), stream=_png(430, 213))
    ai = CountingAI()
    pages, *_ = extract.extract(doc.tobytes(), "pdf", ai, {}, image_ocr=False)
    assert ai.calls == 0 and ai.figs == 0 and "[그림" not in pages[0]["text"]


def _chart_pdf() -> bytes:
    doc = pymupdf.open()
    _page(doc).insert_image(pymupdf.Rect(300, 200, 530, 330), stream=_png(430, 213))
    return doc.tobytes()


def test_upload_image_ocr_option(make_client):
    """그림 속 글자 읽기는 기본 켬 (v0.16, 화면 선택 제거) — 업로드 폼 image_ocr=false 로 문서마다 끌 수 있다."""
    import sys
    upload = sys.modules["conftest"].upload
    with make_client() as c:
        off = c.post("/api/documents", files={"file": ("끔.pdf", _chart_pdf(), "application/pdf")},
                     data={"image_ocr": "false"}).json()
        assert off["ocr_used"] is False and c.get("/api/config").json()["image_ocr_default"] is True
        on = upload(c, _chart_pdf(), "기본.pdf").json()
        assert on["ocr_used"] is True and on["ocr_pages"] == [1]
        d = c.get(f"/api/documents/{on['document_id']}").json()
        assert "| 항목 A | 10 |" in d["text"]
        assert any(b["type"] == "table" and b["rescued"] for b in d["pages"][0]["blocks"])     # 블록이 저장·응답됨


# --- 그림 채우기: OCR 모델이 내용 없이 남긴 큰 image 블록 → 잘라서 그림 읽기 모델로 ---
NO_INK_FALLBACK = {"extract": {"figure_fill": {"uncovered_ink_ratio": 2}}}

def test_parse_blocks_handles_level_tags_and_tables():
    raw = ("<PAGE><BLOCK>title<LEVEL1>[10, 20, 990, 60]<FORK>인구 현황\n"
           "<BLOCK>image[100, 300, 900, 700]<FORK>\n<BLOCK>text[0, 0, 5, 5]<FORK>본문\n"
           "<BLOCK>table[0, 700, 1000, 900]<FORK><table><tr><td>연령<td>값</tr><tr><td><td>69.1%</tr></table>")
    b = extract.parse_ocr_blocks(raw)
    assert [x["type"] for x in b] == ["title", "image", "text", "table"]
    assert b[1] == {"type": "image", "text": "", "bbox": [100, 300, 900, 700]}
    assert b[3]["text"] == "| 연령 | 값 |\n|---|---|\n|  | 69.1% |"                       # HTML 표 → 마크다운 (빈 칸은 그대로)
    assert extract.format_blocks_text(b).startswith("[제목] 인구 현황\n\n[본문] 본문\n\n[표]\n| 연령")   # 빈 그림 블록은 텍스트에서 제외
    assert extract.parse_ocr_blocks("레이아웃 표시 없는 범용 모델 출력") is None


def test_merge_nested_blocks_folds_substrings():
    """바깥이 안쪽 글을 품으면 박스 하나로 — 둥지 박스 정리."""
    blocks = [
        {"type": "text", "text": "앞글", "bbox": None},
        {"type": "chart", "text": "결혼 계획 6,895천명", "bbox": [50, 50, 500, 500]},
        {"type": "text", "text": "6,895천명", "bbox": [100, 100, 300, 200]},
        {"type": "text", "text": "옆 동네", "bbox": [600, 600, 900, 900]},
    ]
    out = extract.merge_overlapping_blocks(blocks)
    assert [(b.get("type"), b.get("text")) for b in out] == [
        ("text", "앞글"),
        ("chart", "결혼 계획 6,895천명"),
        ("text", "옆 동네"),
    ]


def test_merge_keeps_table_and_empty_figure():
    """표는 흡수하지 않고, 빈 그림 바깥(그림 읽기 신호)도 둔다."""
    blocks = [
        {"type": "chart", "text": "차트 전체", "bbox": [0, 0, 1000, 1000]},
        {"type": "table", "text": "| a |\n|---|\n| 1 |", "bbox": [100, 100, 500, 500]},
        {"type": "image", "text": "", "bbox": [0, 0, 1000, 1000]},
        {"type": "text", "text": "차트 전체", "bbox": [100, 100, 200, 200]},
    ]
    out = extract.merge_overlapping_blocks(blocks)
    types = [b["type"] for b in out]
    assert "table" in types and sum(1 for b in out if b["type"] == "image") == 1
    assert len(out) == 3  # 차트 속 빈 글 조각만 흡수


def test_merge_partial_overlap_unions():
    """절반 이상 겹치면 합집합 하나로 (표 제외)."""
    blocks = [
        {"type": "text", "text": "왼쪽 내용", "bbox": [0, 0, 600, 100]},
        {"type": "text", "text": "오른쪽 내용", "bbox": [100, 0, 800, 100]},
    ]
    out = extract.merge_overlapping_blocks(blocks)
    assert len(out) == 1
    assert out[0]["bbox"] == [0, 0, 800, 100]
    assert "왼쪽 내용" in out[0]["text"] and "오른쪽 내용" in out[0]["text"]


def test_clean_figure_text_strips_markdown():
    table = "| 연령 | 값 |\n|---|---|\n| 19~29세 | 0.50명 |\n\\*평균 출생아수"
    assert extract.clean_figure_text(table) == "| 연령 | 값 |\n|---|---|\n| 19~29세 | 0.50명 |\n*평균 출생아수"   # 표는 화면이 그림
    assert extract.clean_figure_text("**제목:** 그래프\n*   A: 10\n\n\n\n• B: 20") == "제목: 그래프\n- A: 10\n- B: 20"


def test_figure_block_kept_as_container_tables_follow():
    """그림 블록은 남아 그 안의 글을 담고(화면 '그림' + '그림 판독'), Surya 표는 바로 뒤 표 블록으로."""
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_image(p.rect, stream=_png(600, 850))
    pages, *_ = extract.extract(doc.tobytes(), "pdf", CountingAI(), NO_INK_FALLBACK)
    bl = pages[0]["blocks"]
    i = next(k for k, b in enumerate(bl) if b["type"] == "image")
    assert bl[i]["text"] == "가짜 그래프" and bl[i]["rescued"] and bl[i]["bbox"] == [100, 300, 900, 700]
    assert bl[i + 1]["type"] == "table" and "| 항목 A | 10 |" in bl[i + 1]["text"]


def test_read_figure_surya_maps_coords_and_dedupes():
    raw = ("<|Section-Header|><|0|><|0|><|1000|><|200|><h2>결혼 계획</h2>"
           "<|Table|><|0|><|200|><|1000|><|1000|><table><tr><th>연령<th>있음<tr><td>19~29세<td>69.1%</table>")
    page_blocks = [{"type": "title", "text": "결혼 계획", "bbox": [0, 0, 400, 50]}]
    kids = extract.read_figure(raw, [500, 0, 1000, 1000], page_blocks)
    assert [k["type"] for k in kids] == ["table"]                                     # 쪽에 이미 있는 제목은 뺌
    assert kids[0]["bbox"] == [500, 200, 1000, 1000] and kids[0]["rescued"] is True    # 조각 좌표 → 쪽 좌표


def test_infographic_page_empty_image_blocks_are_filled():
    """글자 없는 인포그래픽 쪽 → 쪽 전체 OCR → 빈 image 블록 자리에 그림 읽기 결과."""
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_image(p.rect, stream=_png(600, 850))
    ai = CountingAI()
    pages, ocr_model, _, _ = extract.extract(doc.tobytes(), "pdf", ai, NO_INK_FALLBACK)
    assert ai.calls == 1 and ai.figs == 1 and ocr_model == "fake-ocr + fake-figure"
    assert pages[0]["source"] == "ocr" and "| 항목 B | 20 |" in pages[0]["text"]
    assert not any(b["type"] == "image" and not b["text"] for b in pages[0]["blocks"])   # 빈 그림 블록이 채워짐


def test_figure_fill_can_be_disabled_and_failure_is_not_fatal():
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_image(p.rect, stream=_png(600, 850))
    off = CountingAI()
    pages, *_ = extract.extract(doc.tobytes(), "pdf", off, {"extract": {"figure_fill": {"enabled": False}}})
    assert off.figs == 0 and "[표]" not in pages[0]["text"]
    assert any(b["type"] == "image" and not b["text"] for b in pages[0]["blocks"])      # 빈 그림 블록은 위치만 남음

    from app.errors import AIUnavailable

    class Broken(CountingAI):
        def figure(self, png):
            raise AIUnavailable("그림 읽기 모델 없음")
    pages, ocr_model, _, _ = extract.extract(doc.tobytes(), "pdf", Broken(), {})
    assert ocr_model == "fake-ocr" and "[표]" not in pages[0]["text"] and pages[0]["text"]


def test_image_file_empty_block_is_filled():
    ai = CountingAI()
    pages, *_ = extract.extract(_png(800, 600), "image", ai, NO_INK_FALLBACK)
    assert ai.figs == 1 and "| 항목 A | 10 |" in pages[0]["text"]


class LayoutAI(CountingAI):
    """정해 둔 OCR 출력을 돌려주는 가짜."""
    def __init__(self, raw, fig="제목: 그래프\n- 19~29세: 없음 30.9%, 있음 69.1%"):
        super().__init__()
        self.raw, self.fig = raw, fig

    def ocr(self, png):
        self.calls += 1
        return self.raw, "fake-ocr"

    def figure(self, png):
        self.figs += 1
        return (self.fig if self.figs == 1 or self.fig in ("없음",) or "보이지" in self.fig
                else f"{self.fig}\n({self.figs}번째 그림)"), "fake-figure"     # 그림마다 다른 답 (같은 글은 중복 제거되므로)


def _chart_image() -> bytes:
    """왼쪽: 제목 글자 자리, 오른쪽 절반: 막대그래프 (잉크)."""
    im = Image.new("RGB", (1000, 400), "white")
    d = ImageDraw.Draw(im)
    d.rectangle([20, 20, 300, 60], fill=(30, 30, 30))
    for i in range(5):
        d.rectangle([550, 60 + i * 60, 550 + 80 * (i + 1) // 2 + 100, 90 + i * 60], fill=(30, 120, 170))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def test_empty_block_of_any_type_is_filled():
    """그래프를 image 가 아닌 다른 종류(chart·table 등)로 내용 없이 표시해도 그림 읽기로 채운다. <FORK> 가 빠진 블록도."""
    raw = "<PAGE><BLOCK>title[20, 50, 300, 150]<FORK>결혼 계획\n<BLOCK>chart[540, 100, 1000, 900]<FORK>\n<BLOCK>table[540, 100, 1000, 900]"
    ai = LayoutAI(raw)
    pages, *_ = extract.extract(_chart_image(), "image", ai, NO_INK_FALLBACK)
    t = pages[0]["text"]
    assert ai.figs == 2 and "[차트]\n제목: 그래프" in t and "[표]\n제목: 그래프" in t and "결혼 계획" in t   # 원래 블록 종류 유지
    assert [b["type"] for b in pages[0]["blocks"]] == ["title", "chart", "table"]


def test_skipped_chart_triggers_full_page_figure_read():
    """OCR 이 오른쪽 그래프를 블록으로 표시조차 안 하면(블록 밖 잉크 많음) 쪽 전체를 그림 읽기로 한 번 더."""
    ai = LayoutAI("<PAGE><BLOCK>title[20, 50, 300, 150]<FORK>결혼 계획\n")
    pages, *_ = extract.extract(_chart_image(), "image", ai, {})
    assert ai.figs == 1 and "69.1%" in pages[0]["text"]
    covered = LayoutAI("<PAGE><BLOCK>title[20, 50, 300, 150]<FORK>결혼 계획\n<BLOCK>text[540, 100, 1000, 900]<FORK>19~29세 69.1%")
    extract.extract(_chart_image(), "image", covered, {})
    assert covered.figs == 0                                   # 블록이 그래프를 덮고 내용도 있으면 추가 읽기 없음


def test_figure_model_no_text_answer_is_dropped():
    """사진만 있는 블록에 그림 읽기 모델이 '글자 없음' 이라고 답하면 원문에 넣지 않는다."""
    raw = "<PAGE><BLOCK>title[20, 50, 300, 150]<FORK>결혼 계획\n<BLOCK>image[0, 0, 500, 1000]<FORK>\n"
    for answer in ["없음", "이미지에 텍스트나 숫자가 포함된 그래프, 도표, 인포그래픽이 보이지 않습니다. 제공된 이미지는 두 사람이 서 있는 사진입니다."]:
        pages, *_ = extract.extract(_chart_image(), "image", LayoutAI(raw, answer), NO_INK_FALLBACK)
        assert "[그림]" not in pages[0]["text"] and "보이지 않습니다" not in pages[0]["text"]


# --- v0.14: 텍스트 레이어 쪽도 블록 (제목·본문·표, 읽기 순서) ---
def test_text_page_blocks_titles_spaces_and_tables():
    doc = pymupdf.open()
    p = doc.new_page(width=595, height=842)
    p.insert_font(fontname="kr", fontfile=KO_FONT)
    x = 50
    for word in ["추진", "배경"]:                       # rhwp 처럼 공백 없이 한 글자씩 + 큰 글씨 → 제목
        for ch in word:
            p.insert_text((x, 80), ch, fontname="kr", fontsize=20)
            x += 20
        x += 9
    p.insert_textbox(pymupdf.Rect(50, 110, 545, 200), BODY, fontname="korea", fontsize=11)
    for y0, (a, b) in ((260, ("구분", "값")), (300, ("인구", "10"))):          # 2행 표 (선으로 그림)
        p.insert_textbox(pymupdf.Rect(60, y0, 300, y0 + 20), a, fontname="korea", fontsize=11)
        p.insert_textbox(pymupdf.Rect(310, y0, 530, y0 + 20), b, fontname="korea", fontsize=11)
    for y in (250, 290, 330):
        p.draw_line((50, y), (540, y))
    for xx in (50, 305, 540):
        p.draw_line((xx, 250), (xx, 330))
    doc = pymupdf.open(stream=doc.tobytes())          # 그린 선이 표로 인식되려면 저장본으로
    plan = _plan(doc)
    kinds = [(b["type"], b["text"]) for b in plan.blocks]
    assert kinds[0] == ("title", "추진 배경")                                   # 띄어쓰기 복원 + 제목
    assert kinds[1][0] == "text" and kinds[1][1].startswith("본문 텍스트")
    assert ("table", "| 구분 | 값 |\n|---|---|\n| 인구 | 10 |") in kinds                 # 표 → 마크다운
    assert all(0 <= v <= 1000 for b in plan.blocks for v in b["bbox"])
    pages, *_ = extract.extract(doc.tobytes(), "pdf", CountingAI(), {})
    assert pages[0]["text"].startswith("[제목] 추진 배경\n\n[본문] 본문 텍스트")


def test_real_doc_tables_become_markdown():
    """실문서(bench/samples_real/arch_10p.pdf): 병합 칸 때문에 어긋난 열을 합쳐 표로."""
    from pathlib import Path
    pdf = Path(__file__).resolve().parents[2] / "bench" / "samples_real" / "arch_10p.pdf"
    tables = [b["text"] for b in pdf_layout.text_blocks(pymupdf.open(pdf)[1]) if b["type"] == "table"]
    assert tables and tables[0].startswith("| 계층 | 구성요소 | 역할 | 소스 위치 | 관련 요구사항 |\n|---|---|---|---|---|")


def test_table_worker_crash_is_isolated():
    """자식 프로세스가 죽어도(세그폴트 포함) 부모는 살아서 표 없이 진행."""
    import sys
    abort = [sys.executable, "-c", "import os; os.abort()"]
    assert pdf_layout._run_table_worker(abort, b"%PDF-1.4 fake", 30) == []
    badexit = [sys.executable, "-c", "import sys; sys.exit(3)"]
    assert pdf_layout._run_table_worker(badexit, b"%PDF-1.4 fake", 30) == []


def test_safe_find_tables_skips_pages_without_lines(monkeypatch):
    """벡터 선이 없으면 자식 프로세스를 띄우지 않는다."""
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "plain text no lines")
    monkeypatch.setattr("subprocess.run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not spawn")))
    assert pdf_layout._safe_find_tables(doc[0]) == []


def _ruled_page(n_rows=3, vlines=True):
    """합성 표 쪽: 3열 × (헤더+n행), 가로선 (+세로선 옵션)."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    cols = [50, 200, 380, 545]
    rows = [100 + i * 60 for i in range(n_rows + 2)]
    for j, x in enumerate(cols[:-1]):
        page.insert_textbox(pymupdf.Rect(x + 3, 100, cols[j + 1] - 3, 130), f"H{j}", fontsize=10)
    for i, y in enumerate(rows[1:-1]):
        for j, x in enumerate(cols[:-1]):
            page.insert_textbox(pymupdf.Rect(x + 3, y + 3, cols[j + 1] - 3, rows[i + 2] - 3),
                                f"R{i}C{j}", fontsize=10)
    for y in rows:
        page.draw_line(pymupdf.Point(cols[0], y), pymupdf.Point(cols[-1], y))
    if vlines:
        for x in cols:
            page.draw_line(pymupdf.Point(x, rows[0]), pymupdf.Point(x, rows[-1]))
    return page


def test_horizontal_only_table_becomes_single_markdown(monkeypatch):
    """세로선 없는 표(가로선만)도 마크다운 표 한 덩이로 — find_tables 세그폴트 상황 재현."""
    page = _ruled_page(vlines=False)
    monkeypatch.setattr(pdf_layout, "_safe_find_tables", lambda page: [])
    blocks = pdf_layout.text_blocks(page) or []
    tables = [b for b in blocks if b["type"] == "table"]
    assert len(tables) == 1
    rows = tables[0]["text"].strip().splitlines()
    assert len(rows) == 5 and rows[1].startswith("|---")   # 헤더+구분+3행
    assert rows[0].count("|") == 4                         # 3열(앞뒤+구분 2)


def test_full_grid_table_not_duplicated():
    """격자 완성 표는 find_tables 결과만 쓰고 추론분이 중복 등록되지 않는다."""
    page = _ruled_page(vlines=True)
    blocks = pdf_layout.text_blocks(page) or []
    assert sum(1 for b in blocks if b["type"] == "table") == 1


def test_no_rules_no_inferred_table():
    """선 없는 일반 본문에서는 표를 추론하지 않는다."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(pymupdf.Rect(50, 100, 545, 300), "Lonely paragraph one. " * 10, fontsize=11)
    page.insert_textbox(pymupdf.Rect(50, 320, 545, 500), "Lonely paragraph two. " * 10, fontsize=11)
    blocks = pdf_layout.text_blocks(page) or []
    assert all(b["type"] != "table" for b in blocks)


def test_numbered_title_band_splits_tables():
    """선 사이 한 줄 번호 제목(1.3 …)이 있으면 거기서 표를 가른다."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    cols = [50, 200, 545]
    rows = [100, 140, 180, 220, 260, 300, 340]
    for i, y in enumerate(rows[1:-1]):
        if i == 2:
            continue                                         # 제목 밴드(220~260)는 비워둠
        for j, x in enumerate(cols[:-1]):
            page.insert_textbox(pymupdf.Rect(x + 3, y + 3, cols[j + 1] - 3, rows[i + 2] - 3),
                                f"R{i}C{j}", fontsize=10)
    page.insert_textbox(pymupdf.Rect(53, 223, 300, 250), "1.3 Next", fontsize=11)
    for y in rows:
        page.draw_line(pymupdf.Point(cols[0], y), pymupdf.Point(cols[-1], y))
    blocks = pdf_layout.text_blocks(page) or []
    tables = [b for b in blocks if b["type"] == "table"]
    assert len(tables) == 2                                # 제목 밴드 위·아래로 분리
    assert any("1.3 Next" in (b.get("text") or "") for b in blocks if b["type"] != "table")
