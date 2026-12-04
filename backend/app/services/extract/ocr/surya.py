"""Surya 2.5 출력 파서 (조각 판독 + 실패 그림 구조대).

형식: <|종류|><|x1|><|y1|><|x2|><|y2|><html>… (좌표는 크롭 기준 0~1000).
우리 블록 [{type, text, bbox}] 로 바꾸고, bbox 는 페이지 기준으로 되돌린다.
차트 데이터 표는 마크다운으로, 영어 설명 prose 는 버린다 (오해석이 잦음).
"""
from __future__ import annotations

import re

_HEAD = re.compile(r"<\|([A-Za-z][A-Za-z0-9 _-]*)\|>\s*<\|(\d+)\|>\s*<\|(\d+)\|>\s*<\|(\d+)\|>\s*<\|(\d+)\|>")
_FRAG = re.compile(r"<\|[^<>\n]*\|?>?")
_TAG = re.compile(r"<[^<>\n]*>")
_BARE_NUM = re.compile(r"[\d\s.,\-–—()]+")


def is_bare_number(text: str) -> bool:
    """글자·단위 없는 맨숫자(헛읽기)인지. '202'→True, '8.1%p'·'남자'→False."""
    t = (text or "").strip()
    return bool(t) and _BARE_NUM.fullmatch(t) is not None and "%" not in t and "‰" not in t

TYPES = {
    "sectionheader": "text", "section-header": "text",      # 크롭 속 제목도 내용이다 (페이지 중복은 _dedupe_kids 가 제거)
    "text": "text", "listitem": "text", "list-item": "text", "footnote": "text", "form": "text",
    "figure": "image", "picture": "image", "image": "image",
    "table": "table", "caption": "caption", "equation": "formula",
    "pageheader": None, "page-header": None, "pagefooter": None, "page-footer": None,
}


def _clean_html(t: str) -> str:
    t = _FRAG.sub(" ", t or "")
    t = _TAG.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


def _html_tables(content: str, mark_missing: bool = True) -> list[str]:
    """<table>…</table> 덩어리들을 마크다운으로. 차트 데이터용.

    Surya 는 <tr>/<td> 닫는 태그를 생략하므로 여는 태그 기준 분할로 읽는다.
    """
    out = []
    for m in re.finditer(r"<table[^>]*>(.*?)</table>", content or "", re.S | re.I):
        rows = []
        for row_html in re.split(r"<tr[^>]*>", m.group(1), flags=re.I)[1:]:
            cells = [_clean_html(c) for c in re.split(r"<t[dh][^>]*>", row_html, flags=re.I)[1:]]
            if any(cells):
                rows.append(cells)
        if len(rows) >= 1 and max(map(len, rows)) >= 2:
            n = max(map(len, rows))
            rows = [(r + [""] * n)[:n] for r in rows]
            for r in rows[1:] if mark_missing else []:   # (병합 칸이 많은 문서 표는 표시하지 않음)
                if not r[0]:
                    r[0] = "?"                        # 행 라벨 누락 표시 (값은 유지)
            head, body = rows[0], rows[1:]
            md = ["| " + " | ".join(head) + " |", "|" + "|".join(["---"] * n) + "|"]
            md += ["| " + " | ".join(r) + " |" for r in body]
            out.append("\n".join(md))
    return out


def map_box(box: list[float], crop_rect: list[float]) -> list[int]:
    """크롭 기준 0~1000 → 페이지 기준 0~1000. crop_rect 도 페이지 기준 0~1000."""
    x1, y1, x2, y2 = (float(v) for v in box[:4])
    cx0, cy0, cx1, cy1 = (float(v) for v in crop_rect[:4])
    return [round(cx0 + x1 / 1000 * (cx1 - cx0)), round(cy0 + y1 / 1000 * (cy1 - cy0)),
            round(cx0 + x2 / 1000 * (cx1 - cx0)), round(cy0 + y2 / 1000 * (cy1 - cy0))]


def parse_surya_blocks(raw: str, crop_rect: list[float]) -> list[dict]:
    """[{type, text, bbox}] — 텍스트 없는 블록은 버린다."""
    heads = list(_HEAD.finditer(raw or ""))
    blocks: list[dict] = []
    for i, m in enumerate(heads):
        typ = TYPES.get(m.group(1).lower().replace(" ", ""), "text")
        if typ is None:
            continue
        end = heads[i + 1].start() if i + 1 < len(heads) else len(raw)
        content = raw[m.end():end]
        box = map_box([m.group(2), m.group(3), m.group(4), m.group(5)], crop_rect)
        tables = _html_tables(content)
        for md in tables:
            blocks.append({"type": "table", "text": md, "bbox": box})

        def _drop_bare(match: re.Match) -> str:
            inner = _clean_html(match.group(1))
            return " " if is_bare_number(inner) else match.group(0)   # 맨숫자 = 헛읽기

        content = re.sub(r"<p class=\"img-text\">(.*?)</p>", _drop_bare, content, flags=re.S | re.I)
        rest = re.sub(r"<table[^>]*>.*?</table>", " ", content, flags=re.S | re.I)
        rest = re.sub(r"<p class=\"img-desc\">.*?</p>", " ", rest, flags=re.S | re.I)
        rest = re.sub(r"<p class=\"chart-axes\">.*?</p>", " ", rest, flags=re.S | re.I)
        rest = re.sub(r"<img[^>]*>", " ", rest, flags=re.I)
        text = _clean_html(rest)
        if text and (typ != "table" or not tables) and not (typ != "table" and is_bare_number(text)):
            blocks.append({"type": typ, "text": text, "bbox": box})
    return [b for b in blocks if (b.get("text") or "").strip()]
