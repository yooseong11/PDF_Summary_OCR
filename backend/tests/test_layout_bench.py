"""실문서 레이아웃 벤치 게이트 (bench/samples_real, v0.14 ojh-sub 에서 가져옴).

추출 파이프라인을 **실제 모델**로 돌려 기대값(expected/*.json)과 대조한다 — 사람이 직접 켤 때만 실행:
  PDFBRIEF_LAYOUT_BENCH=1 uv run pytest tests/test_layout_bench.py -s          # 빠른 문서만
  PDFBRIEF_LAYOUT_BENCH=1 PDFBRIEF_LAYOUT_FULL=1 uv run pytest tests/test_layout_bench.py -s   # 9종 전체 (수 분)
켜지 않으면(기본) 모두 건너뛴다 — 평소 `uv run pytest` 는 모델을 띄우지 않는다.
모델·서버 준비 여부는 backend/config.yaml 의 OCR·그림 읽기 모델 기준.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from model_bench.layout_bench import check_record, load_expected

REAL = Path(__file__).resolve().parents[2] / "bench" / "samples_real"
SLOW = {"census_infographic", "arch_10p", "scholarship", "scholarship_converted"}
ENABLED = os.environ.get("PDFBRIEF_LAYOUT_BENCH") == "1"


def _not_ready() -> str | None:
    """실행할 수 없는 이유 (None 이면 실행)."""
    if not ENABLED:
        return "실제 모델 벤치 — PDFBRIEF_LAYOUT_BENCH=1 일 때만 실행"
    from app import config
    from app.services.ai import LocalAI

    ai = LocalAI(config.with_patch({"ai": {"mode": "local"}}))
    for role, spec in [("OCR", ai.ocr_specs[0]), ("그림 읽기", ai.figure_spec)]:
        if spec is None:
            continue
        ok, why = ai._available(spec)
        if not ok:
            return f"{role} 모델 준비 안 됨 ({spec.name}): {why}"
    return None


NOT_READY = _not_ready()


def _cases():
    for ef in sorted((REAL / "expected").glob("*.json")):
        exp = load_expected(ef)
        marks = []
        if NOT_READY:
            marks.append(pytest.mark.skip(reason=NOT_READY))
        elif ef.stem in SLOW and os.environ.get("PDFBRIEF_LAYOUT_FULL") != "1":
            marks.append(pytest.mark.skip(reason="느린 문서 (PDFBRIEF_LAYOUT_FULL=1 로 실행)"))
        yield pytest.param(ef.stem, exp, marks=marks)


@pytest.mark.parametrize("stem,exp", list(_cases()))
def test_layout_bench(stem, exp):
    from app import config
    from app.services.ai import LocalAI
    from app.services.extract import extract

    cfg = config.with_patch({"ai": {"mode": "local"}})
    if exp["kind"] == "hwp":
        from app.services.extract.inputs.hwp import available

        ok, why = available(cfg)
        if not ok:
            pytest.skip(f"rhwp 없음: {why}")
    data = (REAL / exp["doc"]).resolve().read_bytes()
    ai = LocalAI(cfg)
    try:
        t0 = time.perf_counter()
        out = extract(data, exp["kind"], ai, cfg)
        took = time.perf_counter() - t0
    finally:
        ai.shutdown()
    pages = [{"page_no": p["page_no"], "text": p["text"], "blocks": p.get("blocks")} for p in out.pages]
    results = check_record(pages, exp, REAL / "expected", took)
    print(f"\n{stem}: {sum(ok for _, ok, _ in results)}/{len(results)} 통과, {took:.1f}s, 모델 {out.ocr_model}")
    fails = [(n, d) for n, ok, d in results if not ok]
    assert not fails, f"{stem} 회귀: {fails}"
