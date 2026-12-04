"""PDF 쪽 구조 분석 — OCR 을 어디에 쓸지 정한다 (모델 없이 PDF 내부 정보만 읽어 쪽당 수 ms).

판단 (쪽마다)
  1. 텍스트 레이어를 읽는다. 글자 사이 간격으로 띄어쓰기를 복원한다
     (rhwp 가 만든 PDF 는 공백 문자 없이 글자를 좌표에 찍어 '띄어쓰기'가 간격으로만 남는다)
  2. 텍스트 레이어가 깨졌으면(대체 문자·사용자 정의 영역 문자 비율이 높으면) → 쪽 전체 OCR
  3. 글자가 충분한 쪽(min_text_chars 이상) → 텍스트 레이어 사용
       + 쪽 안의 '큰' 이미지(그래프·캡처)만 그 영역을 잘라 OCR
         (작은 로고·아이콘, 여러 쪽에 반복되는 머리말 이미지, 이미 글자가 덮여 있는 이미지는 제외)
  4. 글자가 거의 없는 쪽 → 이미지나 도형이 있으면 쪽 전체 OCR(스캔·인포그래픽), 아무것도 없으면 빈 쪽(OCR 안 함)
참고: Datalab Marker 의 '텍스트 레이어 우선 + 필요한 곳만 OCR' 설계 (ARCHITECTURE D14)
텍스트 레이어 쪽은 블록 [{type: title|text|table|image, text, bbox(0~1000)}] 으로도 돌려준다 (읽기 순서·제목·표 —
묶는 규칙은 model_bench.routing.blocks_from_lines, v0.14 ojh-sub 에서 가져옴. 줄 글자는 여기의 띄어쓰기 복원본).
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import pymupdf

from model_bench.routing import blocks_from_lines, is_title_line

from . import geometry

log = logging.getLogger("pdfbrief.pdf_layout")
_TABLE_WORKER_TIMEOUT = 60

_BROKEN = re.compile(r"[�-\x00-\x08\x0b\x0c\x0e-\x1f]")


@dataclass
class PagePlan:
    mode: str                                   # text | ocr_page | blank
    text: str = ""
    regions: list[pymupdf.Rect] = field(default_factory=list)   # mode=text 일 때 추가로 그림 읽기 할 이미지 영역
    reason: str = ""
    blocks: list[dict] | None = None            # mode=text: 읽기 순서 블록 (regions 는 image 블록으로 끼워 넣음)


def settings(cfg: dict, image_ocr: bool | None = None) -> dict:
    """image_ocr: 업로드 요청에서 정한 값이 있으면 설정 기본값보다 우선."""
    ex = cfg.get("extract", {})
    io = ex.get("image_ocr", {}) or {}
    return {
        "min_chars": int(ex.get("min_text_chars", 20)),
        "image_ocr": bool(io.get("enabled", True)),             # 기본 켬 (v0.16) — 업로드 폼 image_ocr=false 로 문서별로 끌 수 있음
        "min_area": float(io.get("min_area_ratio", 0.02)),      # 쪽 넓이 대비 (2%)
        "min_side": float(io.get("min_side_pt", 40)),            # 짧은 변 최소 (pt)
        "repeat_pages": int(io.get("repeat_pages", 3)),          # 이만큼 이상 쪽에 같은 이미지 → 머리말·로고로 보고 제외
        "covered_chars": int(io.get("covered_chars", 20)),       # 이미지 영역 안에 이미 이만큼 글자가 있으면 제외
        "max_regions": int(io.get("max_regions_per_page", 8)),
        "broken_ratio": float(ex.get("broken_text_ratio", 0.1)),
    } | ({"image_ocr": bool(image_ocr)} if image_ocr is not None else {})


def page_lines(page: pymupdf.Page, gap_ratio: float = 0.25) -> list[list[tuple]]:
    """텍스트 레이어 줄 + 띄어쓰기 복원 → PyMuPDF 블록별 [(x0, y0, x1, y1, 글자, 글자 크기)].
    글자 사이 간격이 글자 크기의 gap_ratio 보다 크면 공백을 넣는다 (원래 공백이 있는 PDF 는 그대로)."""
    out_blocks = []
    for b in page.get_text("rawdict").get("blocks", []):
        if b.get("type") != 0:
            continue
        lines_out = []
        for line in b.get("lines", []):
            horizontal = abs(line.get("dir", (1, 0))[1]) < 0.1
            out, prev, size_max = [], None, 0.0
            for span in line.get("spans", []):
                size = span.get("size") or 10
                for ch in span.get("chars", []):
                    c = ch["c"]
                    if (horizontal and prev is not None and c != " " and prev[0] != " "
                            and ch["bbox"][0] - prev[1] > gap_ratio * size):
                        out.append(" ")
                    out.append(c)
                    prev = (c, ch["bbox"][2])
                    size_max = max(size_max, size)
            s = "".join(out).strip()
            if s:
                x0, y0, x1, y1 = line["bbox"]
                lines_out.append((x0, y0, x1, y1, s, size_max))
        if lines_out:
            out_blocks.append(lines_out)
    return out_blocks


def page_text(page: pymupdf.Page, gap_ratio: float = 0.25) -> str:
    """텍스트 레이어 + 띄어쓰기 복원 (블록은 줄바꿈으로 이음)."""
    return "\n".join("\n".join(ln[4] for ln in b) for b in page_lines(page, gap_ratio)).strip()


def norm_box(page: pymupdf.Page, r) -> list[int]:
    """쪽 좌표 → 0~1000 비율 좌표 (OCR 블록과 같은 기준)."""
    R = page.rect
    return [round((r[0] - R.x0) / R.width * 1000), round((r[1] - R.y0) / R.height * 1000),
            round((r[2] - R.x0) / R.width * 1000), round((r[3] - R.y0) / R.height * 1000)]


def _table_markdown(table, lines: list[tuple]) -> str | None:
    """선으로 그린 표 → 마크다운 표. 칸 글자는 띄어쓰기를 복원한 줄 중 중심이 그 칸에 든 것."""
    rows = []
    for row in table.rows:
        cells = []
        for c in row.cells:
            if c is None:                                      # 병합된 칸
                cells.append("")
                continue
            txt = " ".join(ln[4] for ln in lines
                           if geometry.center_inside(ln, c))
            cells.append(txt.replace("|", "\\|"))
        rows.append(cells)
    if not rows:
        return None
    n = max(len(r) for r in rows)
    rows = [(r + [""] * n)[:n] for r in rows]
    keep = [j for j in range(n) if any(r[j] for r in rows)]   # 표 인식이 만든 빈 열(간격용) 제거
    cols = [[r[j] for r in rows] for j in keep]
    merged: list[list[str]] = []                              # 병합 칸 때문에 어긋난 열: 어느 행에서도 둘 다 차지 않으면 한 열로
    for col in cols:
        if merged and all(not (a and b) for a, b in zip(merged[-1], col)):
            merged[-1] = [a or b for a, b in zip(merged[-1], col)]
        else:
            merged.append(col)
    rows = [list(r) for r in zip(*merged) if any(r)] if merged else []
    n = len(merged)
    if len(rows) < 2 or n < 2:
        return None
    # 칸 나누기가 어긋나 글자를 잃으면(병합 칸·여러 줄 칸 등) 표로 바꾸지 않는다 — 원문 보존이 우선
    inside = [ln for ln in lines if geometry.center_inside(ln, table.bbox)]
    want = sum(len(re.sub(r"\s", "", ln[4])) for ln in inside)
    got = sum(len(re.sub(r"\s", "", c)) for r in rows for c in r)
    if want and got < 0.8 * want:
        return None
    md = ["| " + " | ".join(rows[0]) + " |", "|" + "|".join(["---"] * n) + "|"]
    return "\n".join(md + ["| " + " | ".join(r) + " |" for r in rows[1:]])


_RULE_MIN_SPAN = 200.0   # 가로선으로 칠 최소 길이(pt) — 밑줄·장식선 제외
_RULE_XTOL = 5.0          # 같은 표의 선으로 볼 x 범위 오차
_RULE_MAX_GAP = 120.0     # 이보다 멀리 떨어진 선은 다른 표
_MIN_RULES = 3            # 헤더+1행 이상
_MIN_COLS = 2
_FRAG_GAP = 12.0          # 같은 줄 조각으로 볼 최대 x 간격(pt)
_CELL_GAP = 12.0          # 같은 밴드에서 이보다 벌어지면 다른 칸


def _rule_segments(drawings: list[dict]) -> list[tuple]:
    """가로 벡터 선 → [(x0, y, x1)] (획선·얇은 채우기 사각형 둘 다)."""
    out = []
    for d in drawings or []:
        try:
            for kind, *pts in d.get("items", []):
                if kind != "l" or len(pts) < 2:
                    continue
                (x0, y0), (x1, y1) = pts[0], pts[1]
                if abs(y1 - y0) <= 1.0 and abs(x1 - x0) >= _RULE_MIN_SPAN:
                    out.append((min(x0, x1), (y0 + y1) / 2, max(x0, x1)))
            r = d.get("rect")
            if r is not None and r.width >= _RULE_MIN_SPAN and r.height <= 2.0:
                out.append((r.x0, (r.y0 + r.y1) / 2, r.x1))
        except (TypeError, AttributeError, IndexError):
            continue
    seen, uniq = set(), []
    for x0, y, x1 in sorted(out, key=lambda s: (s[1], s[0])):
        key = (round(x0), round(y), round(x1))
        if key not in seen:
            seen.add(key)
            uniq.append((x0, y, x1))
    return uniq


def _infer_ruled_tables(page: pymupdf.Page, lines: list[tuple]) -> list:
    """가로선만 있는 표(세로선 없음 → find_tables 포기)를 글자 정렬로 추론.
    연속된 가로선 사이 밴드=행, x0 군집=열. find_tables 결과와 같은 모양
    [{bbox, rows}] (SimpleNamespace) 으로 돌려준다. 실패하면 []."""
    try:
        drawings = page.get_drawings()
    except Exception:
        return []
    rules = _rule_segments(drawings)
    if len(rules) < _MIN_RULES:
        return []
    groups: list[list[tuple]] = []
    for s in rules:
        if (groups and abs(s[0] - groups[-1][-1][0]) <= _RULE_XTOL
                and abs(s[2] - groups[-1][-1][2]) <= _RULE_XTOL
                and s[1] - groups[-1][-1][1] <= _RULE_MAX_GAP):
            groups[-1].append(s)
        else:
            groups.append([s])
    found = []

    def _emit_sub(sg: list[tuple], merged_all: list[tuple]) -> None:
        # 밴드(선 사이)마다 x 간격으로 셀을 가르고, 셀이 가장 많은 밴드를
        # 열 기준으로 삼는다. 전역 x0 군집을 쓰면 줄바꿈 들여쓰기 때문에
        # 같은 열이 여러 열로 쪼개지므로 금지.
        if len(sg) < _MIN_RULES:
            return
        rx0 = sorted(s[0] for s in sg)[len(sg) // 2]
        rx1 = sorted(s[2] for s in sg)[len(sg) // 2]
        top, bottom = sg[0][1], sg[-1][1]
        # 조각 병합된 줄 중 이 구간 안에 든 것만 (제목 줄은 자동 제외)
        inside = [ln for ln in merged_all
                  if top < (ln[1] + ln[3]) / 2 < bottom]
        if len(inside) < 4:
            return
        ref: list[list[tuple]] = []
        for i in range(len(sg) - 1):
            y0, y1 = sg[i][1], sg[i + 1][1]
            bl = sorted([ln for ln in inside
                         if y0 <= (ln[1] + ln[3]) / 2 <= y1], key=lambda l: l[0])
            cells: list[list[tuple]] = []
            for ln in bl:
                if cells and ln[0] - cells[-1][-1][2] <= _CELL_GAP:
                    cells[-1].append(ln)
                else:
                    cells.append([ln])
            if len(cells) > len(ref):
                ref = cells
        if len(ref) < _MIN_COLS:
            return
        edges = [rx0]
        for a, b in zip(ref, ref[1:]):
            ax1 = max(l[2] for l in a)
            bx0 = min(l[0] for l in b)
            edges.append((ax1 + bx0) / 2)
        edges.append(rx1)
        rows = []
        for i in range(len(sg) - 1):
            y0, y1 = sg[i][1], sg[i + 1][1]
            rows.append(SimpleNamespace(cells=[[edges[j], y0, edges[j + 1], y1]
                                               for j in range(len(ref))]))
        found.append(SimpleNamespace(bbox=[rx0, top, rx1, bottom], rows=rows))

    for g in groups:
        if len(g) < _MIN_RULES:
            continue
        rx0 = sorted(s[0] for s in g)[len(g) // 2]
        rx1 = sorted(s[2] for s in g)[len(g) // 2]
        top, bottom = g[0][1], g[-1][1]
        cand = [ln for ln in lines
                if top < (ln[1] + ln[3]) / 2 < bottom and rx0 - 5 <= ln[0] <= rx1 + 5]
        if len(cand) < 4:
            continue
        # 같은 시각 줄 조각(rawdict 분리)을 먼저 합친다 — 안 그러면 조각 시작점마다
        # 가짜 열이 생긴다. y0·y1이 거의 같은(같은 줄) + x가 붙어 있을 때만 합친다.
        # y겹침만 보면 행간이 좁을 때 다음 행·옆 열까지 끌어안으므로 금지.
        # y0 소수점 정렬(y0가 0.01씩 어긋난 조각이 x0 순서를 뒤집어 병합 상대를
        # 잃어버리므로)은 반올림해서 안정화한다.
        merged: list[tuple] = []
        for ln in sorted(cand, key=lambda l: (round(l[1], 1), l[0])):
            if (merged and abs(ln[1] - merged[-1][1]) <= 3.0
                    and abs(ln[3] - merged[-1][3]) <= 5.0
                    and -2.0 <= ln[0] - merged[-1][2] <= _FRAG_GAP):
                m = merged[-1]
                merged[-1] = (m[0], min(m[1], ln[1]), max(m[2], ln[2]), max(m[3], ln[3]),
                              m[4] + ln[4], max(m[5], ln[5]))
            else:
                merged.append(ln)
        # 밴드 하나를 혼자 가로지르는 긴 줄(다음 소제목 등)이면 거기서 표를 가른다.
        # 제목 줄은 어느 쪽 표에도 안 들어가고 본문 블록으로 남는다.
        by_band: dict[int, list[tuple]] = {}
        for ln in merged:
            cy = (ln[1] + ln[3]) / 2
            i = next((i for i in range(len(g) - 1) if g[i][1] <= cy <= g[i + 1][1]), None)
            if i is not None:
                by_band.setdefault(i, []).append(ln)
        sizes = sorted(l[5] for l in merged if l[5] > 0)
        body = sizes[len(sizes) // 2] if sizes else 0
        cuts = sorted(i for i, ls in by_band.items()
                      if len(ls) == 1 and 0 < i < len(g) - 2
                      and (ls[0][2] - ls[0][0] > 0.7 * (rx1 - rx0)
                           or is_title_line(ls[0][4], ls[0][5], body)))
        subs, start = [], 0
        for c in cuts:
            subs.append(g[start:c + 1])
            start = c + 1
        subs.append(g[start:])
        for sg in subs:
            _emit_sub(sg, merged)
    return found



def _run_table_worker(argv: list[str], pdf_bytes: bytes, timeout_s: float) -> list:
    """표 탐색 자식 프로세스 실행 → [{bbox, rows}]. 죽으면(세그폴트 포함) []."""
    try:
        p = subprocess.run(argv, input=pdf_bytes, capture_output=True, timeout=timeout_s)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("table worker failed: %s", e)
        return []
    if p.returncode != 0:
        log.warning("table worker died rc=%s: 표 탐색 건너뜀", p.returncode)
        return []
    try:
        found = json.loads(p.stdout.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return []
    return [SimpleNamespace(bbox=t["bbox"],
                            rows=[SimpleNamespace(cells=r) for r in t["rows"]]) for t in found]


def _safe_find_tables(page: pymupdf.Page) -> list:
    """find_tables() 는 특정 PDF 에서 세그폴트를 낸다 (실측: LibreOffice 변환본).
    벡터 선이 있는 쪽만 별도 프로세스로 격리 실행하고, 실패하면 표 없이 진행한다."""
    try:
        drawings = page.get_drawings()
    except Exception:
        return []
    if not any(d.get("items") for d in drawings):
        return []                                               # 벡터 선 없음 → 선 표 없음
    try:
        pdf_bytes = page.parent.tobytes()
        pageno = page.number
    except Exception:
        return []
    worker = str(Path(__file__).with_name("_tables_child.py"))
    return _run_table_worker([sys.executable, worker, str(pageno)], pdf_bytes, _TABLE_WORKER_TIMEOUT)


def text_blocks(page: pymupdf.Page, regions: list[pymupdf.Rect] | None = None) -> list[dict] | None:
    """읽기 순서 블록 (제목·본문·표). 선으로 그린 표는 마크다운 표 블록 하나로 (화면이 표로 그림).
    regions 는 내용 빈 image 블록으로 세로 위치에 끼워 넣는다."""
    lines = [ln for b in page_lines(page) for ln in b]
    tables = _safe_find_tables(page)
    tables += _infer_ruled_tables(page, lines)       # 가로선만 있는 표 (find_tables 포기·세그폴트 대비)
    md_tables = []                                             # (bbox, 마크다운) — 표로 바꾼 칸의 줄은 본문에서 뺀다
    for t in tables:
        md = _table_markdown(t, lines)
        if md:
            md_tables.append((t.bbox, md))
    # 겹치는 표 후보 중재. (1) 둘 이상의 서로 겹치지 않는 표들과 겹치는 후보는
    # 합병 산물로 보고 버린다 (제목 행을 삼킨 벡터 탐색 부분표 vs 분리된 추론표).
    # (2) 나머지는 내용이 긴 쪽만 살린다. 동점이면 먼저 나온 쪽 유지.
    dropped_idx: set[int] = set()
    bboxes = [bb for bb, _ in md_tables]
    for i, (bb, _) in enumerate(md_tables):
        others = [ebb for j, ebb in enumerate(bboxes) if j != i and geometry.overlaps(bb, ebb)]
        if any(not geometry.overlaps(a, b) for k, a in enumerate(others) for b in others[k + 1:]):
            dropped_idx.add(i)
    md_tables = [(bb, md) for i, (bb, md) in enumerate(md_tables) if i not in dropped_idx]
    dropped = [bboxes[i] for i in dropped_idx]
    kept = []
    for bb, md in md_tables:
        for i, (ebb, emd) in enumerate(kept):
            if geometry.overlaps(bb, ebb):
                if len(md) > len(emd):
                    dropped.append(ebb)
                    kept[i] = (bb, md)
                else:
                    dropped.append(bb)
                break
        else:
            kept.append((bb, md))
    md_tables = kept
    rest = [ln for ln in lines if not any(geometry.center_inside(ln, bb) for bb, _ in md_tables)]
    blocks = blocks_from_lines(rest, page.rect.width, page.rect.height,
                               [t.bbox for t in tables
                                if all(t.bbox != bb for bb, _ in md_tables)
                                and not any(geometry.overlaps(t.bbox, d) for d in dropped)]) or []
    for bb, md in md_tables:
        box = norm_box(page, bb)
        at = next((i for i, b in enumerate(blocks) if b["bbox"] and b["bbox"][1] > box[1]), len(blocks))
        blocks.insert(at, {"type": "table", "text": md, "bbox": box})
    for r in regions or []:
        box = norm_box(page, r)
        at = next((i for i, b in enumerate(blocks) if b["bbox"] and b["bbox"][1] > box[1]), len(blocks))
        blocks.insert(at, {"type": "image", "text": "", "bbox": box, "region": True})
    return blocks or None


def image_repeats(doc: pymupdf.Document) -> Counter:
    """같은 이미지(내용 해시)가 몇 쪽에 나오는지 — 머리말 배너·로고 판별용."""
    seen: Counter = Counter()
    for page in doc:
        seen.update({i["digest"] for i in page.get_image_info(hashes=True)})
    return seen


def _chars(s: str) -> int:
    return len(re.sub(r"\s", "", s))


def plan_page(page: pymupdf.Page, repeats: Counter, st: dict) -> PagePlan:
    text = page_text(page)
    n = _chars(text)
    rect = page.rect
    images = page.get_image_info(hashes=True)

    if n >= st["min_chars"]:
        if len(_BROKEN.findall(text)) / n > st["broken_ratio"]:
            return PagePlan("ocr_page", reason="텍스트 레이어 깨짐")
        regions: list[tuple[float, pymupdf.Rect]] = []
        if st["image_ocr"]:
            for im in images:
                r = pymupdf.Rect(im["bbox"]) & rect                 # 쪽 밖으로 나간 부분은 자름
                if r.is_empty:
                    continue
                area = r.width * r.height / (rect.width * rect.height)
                if area < st["min_area"] or min(r.width, r.height) < st["min_side"]:
                    continue                                        # 로고·아이콘
                if repeats[im["digest"]] >= st["repeat_pages"]:
                    continue                                        # 머리말 배너 등 반복 이미지
                if _chars(page.get_textbox(r)) >= st["covered_chars"]:
                    continue                                        # 이미 글자가 덮인 이미지 (OCR 된 스캔 PDF 등)
                if any(abs(r.x0 - o.x0) < 1 and abs(r.y0 - o.y0) < 1 for _, o in regions):
                    continue                                        # 같은 자리 중복
                regions.append((area, r))
        regions.sort(key=lambda x: -x[0])
        picked = sorted((r for _, r in regions[: st["max_regions"]]), key=lambda r: (r.y0, r.x0))   # 읽는 순서
        return PagePlan("text", text=text, regions=picked, blocks=text_blocks(page, picked))

    if images or len(page.get_drawings()) >= 5:
        return PagePlan("ocr_page", reason="글자 없음 + 이미지·도형")    # 스캔본·인포그래픽
    return PagePlan("blank", text=text, reason="빈 쪽")


def render_region(page: pymupdf.Page, r: pymupdf.Rect, max_side: int, dpi: int = 200) -> bytes:
    """이미지 영역만 잘라 PNG 로 (긴 변이 max_side 를 넘지 않게)."""
    zoom = min(dpi / 72, max_side / max(r.width, r.height))
    return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=r).tobytes("png")


def box_rect(page: pymupdf.Page, box, pad: float = 0.0) -> tuple[pymupdf.Rect, list[float]]:
    """0~1000 좌표(+ 쪽 크기 대비 pad 여백) → (쪽 Rect, 실제로 자른 범위 0~1000)."""
    f = geometry.pad_box(box, pad)
    R = page.rect
    rect = pymupdf.Rect(R.x0 + R.width * f[0], R.y0 + R.height * f[1], R.x0 + R.width * f[2], R.y0 + R.height * f[3])
    return rect, [v * 1000 for v in f]
