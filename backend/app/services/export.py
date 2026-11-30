""".txt / .pdf 다운로드 (FR-10, FR-11, IF-05). 파일명: 원본명_summary.(txt|pdf)"""
from __future__ import annotations

from pathlib import Path

import pymupdf

from ..config import BACKEND_DIR

# 한글 폰트: backend/fonts/ 에 둔 파일 > OS 기본 한글 폰트 > PyMuPDF 내장 CJK 폰트
FONT_CANDIDATES = [
    *sorted((BACKEND_DIR / "fonts").glob("*.ttf")),
    Path("C:/Windows/Fonts/malgun.ttf"),                       # Windows 맑은 고딕
    Path("/System/Library/Fonts/AppleSDGothicNeo.ttc"),        # macOS
    Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"),   # Linux (fonts-nanum)
]


def _font_file() -> str | None:
    return next((str(f) for f in FONT_CANDIDATES if Path(f).exists()), None)


def summary_lines(doc: dict, summary: dict, keywords: list[dict], llm_model: str | None) -> list[tuple[str, str]]:
    """[(스타일, 텍스트)] — 스타일: title | meta | h | p | li"""
    ocr = "OCR 사용" if doc["ocr_used"] else "텍스트 추출"
    out = [("title", f"{doc['file_name']} 요약"),
           ("meta", f"{doc['page_count']}쪽 · {ocr} · 요약 모델: {llm_model or '-'} · {doc['created_at'][:10]}"),
           ("h", "한눈에 보기"), ("p", summary["overview"]), ("h", "주요 내용")]
    out += [("li", f"{i}. {p['title']} — {p['description']}") for i, p in enumerate(summary["key_points"], 1)]
    if summary.get("conclusion"):
        out += [("h", "결론"), ("p", summary["conclusion"])]
    out += [("h", "핵심 키워드")]
    by_cat: dict[str, list[str]] = {}
    for k in keywords:
        pages = f" (p.{', '.join(map(str, k['pages']))})" if k["pages"] else ""
        by_cat.setdefault(k["category"], []).append(k["word"] + pages)
    out += [("li", f"[{cat}] " + ", ".join(words)) for cat, words in by_cat.items()] or [("p", "-")]
    return out


def to_txt(lines: list[tuple[str, str]]) -> bytes:
    buf = []
    for style, text in lines:
        if style == "title":
            buf += [text, "=" * 40]
        elif style == "h":
            buf += ["", f"■ {text}"]
        else:
            buf.append(text)
    return ("\n".join(buf) + "\n").encode("utf-8-sig")   # BOM: Windows 메모장에서 한글 깨짐 방지


def to_pdf(lines: list[tuple[str, str]]) -> bytes:
    sizes = {"title": 17, "meta": 9, "h": 13, "p": 10.5, "li": 10.5}
    W, H, M = 595, 842, 56                                  # A4, 여백
    font_file = _font_file()
    font = pymupdf.Font(fontfile=font_file) if font_file else pymupdf.Font("cjk")

    def wrap(text: str, size: float, width: float) -> list[str]:
        rows, cur = [], ""
        for ch in text:
            if font.text_length(cur + ch, fontsize=size) > width:
                cut = cur.rfind(" ")
                if cut > len(cur) * 0.6:                     # 가능하면 띄어쓰기에서 줄바꿈
                    rows.append(cur[:cut])
                    cur = cur[cut + 1:] + ch
                else:
                    rows.append(cur)
                    cur = ch
            else:
                cur += ch
        return rows + [cur]

    doc = pymupdf.open()
    page, y = None, H

    def new_page():
        nonlocal page, y
        page = doc.new_page(width=W, height=H)
        if font_file:
            page.insert_font(fontname="kr", fontfile=font_file)
        y = M

    for style, text in lines:
        size = sizes[style]
        indent = 12 if style == "li" else 0
        gap_before = {"h": 14, "title": 0}.get(style, 3)
        rows = wrap(text, size, W - 2 * M - indent)
        for j, row in enumerate(rows):
            lh = size * 1.6
            if page is None or y + lh > H - M:
                new_page()
            elif j == 0:
                y += gap_before
            y += lh
            color = (0.4, 0.4, 0.4) if style == "meta" else (0.1, 0.25, 0.55) if style == "h" else (0, 0, 0)
            page.insert_text((M + indent, y), row, fontname="kr" if font_file else "korea", fontsize=size, color=color)
        if style == "title":
            page.draw_line((M, y + 8), (W - M, y + 8), color=(0.75, 0.75, 0.75), width=0.7)
            y += 10
    data = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return data
