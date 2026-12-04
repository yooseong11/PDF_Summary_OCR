"""services/extract 패키지 — 쪼갠 뒤에도 공개 이름이 그대로 보이고, 새 부품(Ctx·convert)이 제 일을 하는지."""
from __future__ import annotations

import pytest

from app.services import extract
from app.services.extract import convert
from app.services.extract.context import Ctx
from app.services.ai import FakeAI

PUBLIC = ["Extracted", "SIGNATURES", "clean_figure_text", "clean_ocr_text", "extract", "format_blocks_text",
          "merge_overlapping_blocks", "parse_ocr_blocks", "preview_path", "read_figure", "uncovered_ink", "validate"]


@pytest.mark.parametrize("name", PUBLIC)
def test_public_names_still_importable_from_package(name):
    assert hasattr(extract, name), f"extract.{name} 가 사라짐 — 기존 호출부가 깨진다"
    assert name in extract.__all__


def test_package_attributes_are_functions_not_submodules():
    """extract.extract·extract.validate 는 함수여야 한다 (서브모듈 이름과 겹치면 monkeypatch·호출이 어긋남)."""
    assert callable(extract.extract) and callable(extract.validate)


def test_ctx_defaults_match_old_inline_defaults():
    c = Ctx.from_cfg({}, FakeAI())
    assert (c.dpi, c.max_side, c.max_pages) == (150, 1600, 300)
    assert (c.fig_on, c.fig_min, c.fig_max, c.fig_uncovered) == (True, 0.03, 8, 0.25)
    assert (c.crop_dpi, c.pad) == (300, 0.02)


def test_ctx_reads_config_overrides():
    cfg = {"extract": {"render_dpi": 100, "max_pages": 3, "figure_fill": {"enabled": False, "max_per_page": 2}}}
    c = Ctx.from_cfg(cfg, FakeAI())
    assert (c.dpi, c.max_pages, c.fig_on, c.fig_max) == (100, 3, False, 2)


def test_ctx_used_keeps_order_without_duplicates():
    c = Ctx.from_cfg({}, FakeAI())
    for n in ("ocr-a", "", "fig-b", "ocr-a"):
        c.used(n)
    assert c.models == ["ocr-a", "fig-b"]


def test_ctx_emit_formats_event_and_survives_callback_errors():
    seen = []
    c = Ctx.from_cfg({}, FakeAI(), on_progress=seen.append)
    c.emit(2, 5, "ocr")
    assert seen == [{"page": 2, "pages": 5, "step": "ocr"}]

    def boom(ev):
        raise RuntimeError("화면이 끊김")
    Ctx.from_cfg({}, FakeAI(), on_progress=boom).emit(1, 1, "text")           # 진행 알림 실패가 추출을 막지 않음
    Ctx.from_cfg({}, FakeAI()).emit(1, 1, "text")                             # 콜백 없음도 무방


def test_convert_passes_pdf_and_image_through():
    events = []
    for kind in ("pdf", "image"):
        assert convert.to_pdf_bytes(b"data", kind, {}, lambda *a: events.append(a)) == (b"data", kind, None)
    assert events == []                                                       # 변환하지 않으니 convert 알림도 없음


def test_convert_hwp_and_office_return_pdf_kind_and_converted_copy(monkeypatch):
    events = []
    monkeypatch.setattr(convert.hwp, "to_pdf", lambda data, suffix, cfg: (b"%PDF-hwp:" + suffix.encode(), {}))
    monkeypatch.setattr(convert.office, "to_pdf", lambda data, suffix, cfg: (b"%PDF-office:" + suffix.encode(), {}))
    emit = lambda *a: events.append(a)   # noqa: E731

    pdf, kind, conv = convert.to_pdf_bytes(b"\xd0\xcf\x11\xe0hwp", "hwp", {}, emit)
    assert kind == "pdf" and pdf == conv == b"%PDF-hwp:.hwp"
    pdf, kind, conv = convert.to_pdf_bytes(b"PK\x03\x04hwpx", "hwp", {}, emit)      # HWPX 는 ZIP('PK') 로 구별
    assert pdf == b"%PDF-hwp:.hwpx"
    pdf, kind, conv = convert.to_pdf_bytes(b"PK\x03\x04", "office", {}, emit)
    assert kind == "pdf" and pdf == conv and pdf.startswith(b"%PDF-office:")
    assert events == [(0, 0, "convert")] * 3                                   # 변환마다 'convert' 진행 알림
