"""추출 결과 스냅샷 — 리팩터링 전후로 산출물이 그대로인지 확인한다 (실제 모델 불필요, FakeAI 사용).

  uv run python scripts/snapshot_extract.py --out /tmp/extract_before.json     # 기준 저장
  uv run python scripts/snapshot_extract.py --check /tmp/extract_before.json   # 기준과 비교 (다르면 종료코드 1)

입력: bench/samples 의 PDF·이미지 + 표·그림·스캔·잉크 많은 스캔·다중 프레임 TIFF 합성 입력.
소요 시간처럼 매번 달라지는 값은 저장하지 않는다. 추가 파일은 인자로 넘기면 같이 돈다 (pdf/png/jpg).
"""
from __future__ import annotations

import argparse
import difflib
import io
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import pymupdf  # noqa: E402
from PIL import Image  # noqa: E402

from app.services import extract  # noqa: E402
from app.services.ai import FakeAI  # noqa: E402

SAMPLES = BACKEND.parent / "bench" / "samples"


def _synthetic_text_pdf() -> bytes:
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((72, 90), "1. Overview", fontsize=18)
    p.insert_text((72, 130), "This page has a normal text layer for the extractor.", fontsize=11)
    p.insert_text((72, 150), "Second line of the paragraph keeps going a bit longer.", fontsize=11)
    return doc.tobytes()


def _synthetic_table_pdf() -> bytes:
    """선으로 그린 3x3 표 — 가로·세로선 표 추론 경로."""
    doc = pymupdf.open()
    p = doc.new_page()
    x0, y0, w, h = 72, 120, 120, 30
    for r in range(4):
        p.draw_line((x0, y0 + r * h), (x0 + 3 * w, y0 + r * h))
    for c in range(4):
        p.draw_line((x0 + c * w, y0), (x0 + c * w, y0 + 3 * h))
    for r in range(3):
        for c in range(3):
            p.insert_text((x0 + c * w + 8, y0 + r * h + 20), f"r{r}c{c}", fontsize=11)
    p.insert_text((72, 90), "Table page", fontsize=16)
    return doc.tobytes()


def _synthetic_scan_pdf() -> bytes:
    """글자 층이 없는 쪽(이미지만) — OCR 경로. FakeAI 는 이미지 해시로 답하므로 이미지는 고정."""
    img = Image.new("RGB", (600, 800), "white")
    for x in range(60, 540, 4):
        for y in range(100, 140):
            img.putpixel((x, y), (20, 20, 20))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    doc = pymupdf.open()
    p = doc.new_page(width=600, height=800)
    p.insert_image(p.rect, stream=buf.getvalue())
    return doc.tobytes()


def _color_png(w: int, h: int, color=(40, 90, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


def _synthetic_graph_pdf() -> bytes:
    """글자 + 큰 그림이 있는 쪽 — '그림 속 글자도 읽기'(region) 경로."""
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((72, 90), "Graph page", fontsize=16)
    p.insert_text((72, 120), "The chart below is an embedded image.", fontsize=11)
    p.insert_image(pymupdf.Rect(60, 200, 535, 500), stream=_color_png(600, 380))
    return doc.tobytes()


def _synthetic_inky_scan_pdf() -> bytes:
    """OCR 블록 밖에 잉크가 많은 스캔 쪽 — 쪽 전체를 그림 읽기로 한 번 더 하는 경로."""
    img = Image.new("RGB", (600, 800), "white")
    for x in range(40, 560):
        for y in range(520, 780):
            img.putpixel((x, y), (30, 30, 30))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    doc = pymupdf.open()
    p = doc.new_page(width=600, height=800)
    p.insert_image(p.rect, stream=buf.getvalue())
    return doc.tobytes()


def _synthetic_tiff() -> bytes:
    """2프레임 TIFF — 장마다 한 쪽."""
    frames = [Image.new("RGB", (300, 400), c) for c in ("white", (235, 235, 235))]
    buf = io.BytesIO()
    frames[0].save(buf, "TIFF", save_all=True, append_images=frames[1:])
    return buf.getvalue()


def _cases(extra: list[str]) -> list[tuple[str, bytes, str]]:
    cases = [
        ("synthetic_text.pdf", _synthetic_text_pdf(), "pdf"),
        ("synthetic_table.pdf", _synthetic_table_pdf(), "pdf"),
        ("synthetic_scan.pdf", _synthetic_scan_pdf(), "pdf"),
        ("synthetic_graph.pdf", _synthetic_graph_pdf(), "pdf"),
        ("synthetic_inky_scan.pdf", _synthetic_inky_scan_pdf(), "pdf"),
        ("synthetic_two_frames.tiff", _synthetic_tiff(), "image"),
    ]
    files = [SAMPLES / n for n in ("ko_report.pdf", "ko_report_p1.png", "ko_report_p1_scan.jpg")]
    files += [Path(p) for p in extra]
    for f in files:
        if not f.exists():
            print(f"(건너뜀: {f} 없음)", file=sys.stderr)
            continue
        kind = "pdf" if f.suffix.lower() == ".pdf" else "image"
        cases.append((f.name, f.read_bytes(), kind))
    return cases


def snapshot(extra: list[str]) -> dict:
    out: dict = {}
    for name, data, kind in _cases(extra):
        res = extract.extract(data, kind, FakeAI(), {}, image_ocr=True)
        out[name] = {
            "ocr_model": res.ocr_model,
            "converted_pdf": res.converted_pdf is not None,
            "pages": [
                {"page_no": pg.get("page_no"), "source": pg.get("source"), "text": pg.get("text"),
                 "blocks": pg.get("blocks")}
                for pg in res.pages
            ],
        }
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--out", help="스냅샷 저장 경로")
    g.add_argument("--check", help="이 스냅샷과 지금 결과를 비교")
    ap.add_argument("files", nargs="*", help="추가로 돌릴 pdf/png/jpg")
    a = ap.parse_args()

    cur = json.dumps(snapshot(a.files), ensure_ascii=False, indent=1, sort_keys=True)
    if a.out:
        Path(a.out).write_text(cur, encoding="utf-8")
        n = len(json.loads(cur))
        print(f"저장: {a.out} ({n}개 문서)")
        return 0
    base = Path(a.check).read_text(encoding="utf-8")
    if base == cur:
        print("스냅샷 일치 — 산출물 변화 없음")
        return 0
    diff = difflib.unified_diff(base.splitlines(), cur.splitlines(), "기준", "현재", lineterm="", n=2)
    print("\n".join(list(diff)[:80]))
    print("스냅샷 불일치", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
