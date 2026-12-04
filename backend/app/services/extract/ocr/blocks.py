"""OCR 결과 정리: 레이아웃 표시 제거, 블록 [{type, text, bbox(0~1000)}] 파싱, 겹침 병합, '[종류] 내용' 텍스트.

모델 출력 형식 두 가지를 읽는다 (Unlimited-OCR-2 의 <BLOCK>…<FORK>, DeepSeek-OCR 계열의 <|ref|>…<|det|>).
"""
from __future__ import annotations

import html
import re

from PIL import Image

from model_bench.text_blocks import BLOCK_LABELS

from .. import geometry
from .surya import _html_tables
from ...textutil import squash

_REF = re.compile(r"<\|ref\|>.*?<\|/ref\|>", re.S)
_DET = re.compile(r"<\|det\|>(.*?)<\|/det\|>", re.S)
# <BLOCK>종류[x0, y0, x1, y1]<FORK>내용 — 종류 뒤에 <LEVEL1> 같은 제목 단계가 붙기도 한다 (고해상도 입력에서 확인)
_BLOCK = re.compile(r"<BLOCK>\s*[A-Za-z_]+\s*(?:<LEVEL\d+>)?\s*\[[^\]]*\]\s*(<FORK>)?")
_TAGS = re.compile(r"<\|[^|>]*\|>|</?(PAGE|BLOCK|FORK)>|</?LEVEL\d+>")
_BLOCK_HEAD = re.compile(r"<BLOCK>\s*([A-Za-z_]+)\s*(?:<LEVEL\d+>)?\s*\[([^\]]*)\]\s*(?:<FORK>)?")
_REF_HEAD = re.compile(r"<\|ref\|>\s*([^<|]+?)\s*<\|/ref\|>")
_NUM = re.compile(r"[-+]?\d+(?:\.\d+)?")
_STRUCT_TAGS = re.compile(r"</?(?:table|td|tr|th|br|hr)[^>]*>", re.I)
_TABLE_HTML = re.compile(r"<table[^>]*>.*?</table>", re.S | re.I)

FIGURE_TYPES = frozenset({"image", "figure", "chart", "picture"})   # 내용 없이 남으면 '그림 읽기' 대상이 되는 블록 종류


def clean_ocr_text(raw: str) -> str:
    """OCR 모델의 레이아웃 표시(블록 종류·좌표·특수 토큰)를 지우고 줄바꿈은 유지."""
    t = _REF.sub("", raw or "")
    t = _DET.sub("", t)
    t = _BLOCK.sub("", t)
    t = _TAGS.sub("", t)
    t = html.unescape(_STRUCT_TAGS.sub(" ", t))
    lines = [ln.rstrip() for ln in t.splitlines()]
    t = "\n".join(lines).strip()
    return re.sub(r"\n{3,}", "\n\n", t)


def _bbox(s: str) -> list[int] | None:
    nums = _NUM.findall(s or "")
    return [int(float(n)) for n in nums[:4]] if len(nums) >= 4 else None


def _block_content(s: str) -> str:
    """블록 내용 정리. HTML 표(<table>)는 마크다운 표로 바꿔 화면이 표로 그리게 한다."""
    if "<table" not in (s or "").lower():
        return clean_ocr_text(s)
    parts, pos = [], 0
    for m in _TABLE_HTML.finditer(s):
        parts.append(clean_ocr_text(s[pos:m.start()]))
        md = _html_tables(m.group(0), mark_missing=False)
        parts.append(md[0] if md else clean_ocr_text(m.group(0)))
        pos = m.end()
    parts.append(clean_ocr_text(s[pos:]))
    return "\n".join(p for p in parts if p)


def parse_ocr_blocks(raw: str) -> list[dict] | None:
    """OCR 출력의 블록 [{type, text, bbox}]. 레이아웃 표시가 없으면(범용 비전 모델) None.
    - Unlimited-OCR-2: <PAGE>? <BLOCK>종류[x1,y1,x2,y2]<FORK>내용 … (내용이 빈 그림 블록도 위치와 함께 남긴다)
    - DeepSeek-OCR 계열: <|ref|>종류<|/ref|><|det|>[[x1,y1,x2,y2]]<|/det|>내용 …"""
    if not raw:
        return None
    heads = [(m.start(), m.end(), m.group(1).lower(), _bbox(m.group(2))) for m in _BLOCK_HEAD.finditer(raw)]
    if not heads and "<|ref|>" in raw:
        for m in _REF_HEAD.finditer(raw):
            det = _DET.search(raw, m.end())
            nxt = raw.find("<|ref|>", m.end())
            box = _bbox(det.group(1)) if det and (nxt < 0 or det.start() < nxt) else None
            heads.append((m.start(), m.end() if not det or (0 <= nxt < det.start()) else det.end(),
                          (m.group(1) or "text").strip().lower(), box))
    if not heads:
        return None
    blocks: list[dict] = []
    first = clean_ocr_text(raw[:heads[0][0]])
    if first:
        blocks.append({"type": "text", "text": first, "bbox": None})
    for i, (_, e, typ, box) in enumerate(heads):
        end = heads[i + 1][0] if i + 1 < len(heads) else len(raw)
        content = _block_content(raw[e:end])
        if content or box is not None:
            blocks.append({"type": typ or "text", "text": content, "bbox": box})
    return merge_overlapping_blocks(blocks) or None


def merge_overlapping_blocks(blocks: list[dict]) -> list[dict]:
    """겹치는 박스를 합친다 (OCR 모델이 뱉은 둥지 박스 정리용).
    - 포함(95% 이상): 안쪽 글이 바깥 글의 부분문자열이면 안쪽을 버린다.
      빈 안쪽은 내용이 있는 바깥에 흡수. 표 블록은 건드리지 않는다(마크다운 보존).
      빈 그림 바깥 + 글 안쪽은 둘 다 둔다(그림 읽기 신호 + 내용).
    - 절반 이상 겹침(IoU 0.6, 표 제외): 합집합 박스 하나로 합친다.
    bbox 없는 블록은 순서대로 둔다."""
    if not blocks:
        return blocks
    out: list[dict] = []
    for b in blocks:
        bb = b.get("bbox")
        if not bb or geometry.box_area(bb) <= 0:
            out.append(b)
            continue
        placed = False
        for o in out:
            ob = o.get("bbox")
            if not ob or geometry.box_area(ob) <= 0:
                continue
            o_text, b_text = squash(o.get("text")), squash(b.get("text"))
            if geometry.inside_frac(bb, ob) >= 0.95 and o.get("type") != "table" and b.get("type") != "table":
                if b_text and o_text and b_text in o_text:
                    placed = True                       # 바깥이 이미 품음
                    break
                if not b_text and b.get("type") not in FIGURE_TYPES and o_text:
                    placed = True                       # 빈 글 조각은 흡수 (빈 그림은 신호라 둠)
                    break
                if not o_text and o.get("type") not in FIGURE_TYPES:
                    o.update(text=b.get("text"), bbox=bb)   # 빈 텍스트 껍데기는 내용으로 교체
                    placed = True
                    break
                continue                                # 빈 그림 바깥·표는 따로 둠
            if (geometry.inside_frac(ob, bb) >= 0.95 and o.get("type") != "table" and b.get("type") != "table"
                    and o.get("type") not in FIGURE_TYPES):
                if not o_text or (b_text and o_text in b_text):
                    o.update(text=b.get("text"), bbox=bb, type=b.get("type") or o.get("type"))
                    placed = True                       # 안쪽이 더 알차면 교체
                    break
                continue
            if geometry.iou(bb, ob) >= 0.6 and o.get("type") != "table" and b.get("type") != "table":
                ux0, uy0 = min(bb[0], ob[0]), min(bb[1], ob[1])
                ux1, uy1 = max(bb[2], ob[2]), max(bb[3], ob[3])
                if o_text and b_text and b_text not in o_text and o_text not in b_text:
                    o["text"] = (o.get("text") or "") + "\n" + (b.get("text") or "")
                elif b_text and len(b_text) > len(o_text):
                    o["text"] = b.get("text")
                o["bbox"] = [ux0, uy0, ux1, uy1]
                placed = True                           # 합집합 하나로
                break
        if not placed:
            out.append(b)
    return out


def format_blocks_text(blocks: list[dict]) -> str:
    """블록 → 요약·검색용 '[종류] 내용' 텍스트 (여러 줄·표는 표시를 윗줄에). 글자 없는 블록은 넣지 않는다."""
    out = []
    for b in blocks:
        text = (b.get("text") or "").strip()
        if not text:
            continue
        label = BLOCK_LABELS.get((b.get("type") or "").lower(), b.get("type") or "본문")
        out.append(f"[{label}]\n{text}" if "\n" in text else f"[{label}] {text}")
    return "\n\n".join(out)


def uncovered_ink(img: Image.Image, boxes: list) -> float:
    """쪽 이미지의 '잉크'(배경색과 다른 픽셀) 중 OCR 블록 어디에도 안 들어간 비율.
    OCR 모델이 그래프를 블록으로 표시조차 하지 않고 건너뛴 경우를 잡는다 (빈 여백은 잉크가 아니라 무시)."""
    g = img.convert("L")
    g.thumbnail((200, 200))
    w, h = g.size
    px = g.load()
    covered = [[False] * w for _ in range(h)]
    for x0, y0, x1, y1 in boxes:
        for y in range(max(0, int(y0 * h / 1000)), min(h, int(y1 * h / 1000) + 1)):
            for x in range(max(0, int(x0 * w / 1000)), min(w, int(x1 * w / 1000) + 1)):
                covered[y][x] = True
    hist = g.histogram()
    bg = max(range(256), key=hist.__getitem__)          # 가장 흔한 밝기 = 배경 (흰색이 아닌 배경색도 처리)
    ink = out = 0
    for y in range(h):
        for x in range(w):
            if abs(px[x, y] - bg) > 25:
                ink += 1
                out += not covered[y][x]
    return out / ink if ink else 0.0
