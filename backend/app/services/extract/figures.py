"""그림 읽기 (ARCHITECTURE D15·D17): OCR 이 내용 없이 남긴 큰 블록·그림 영역을 잘라 ai.figure(Surya)로 한 번씩 읽는다.

모든 쪽을 처리한 뒤 한꺼번에 (llama-server 동시 1개 → 모델 전환 1번).
"""
from __future__ import annotations

import logging
import re

from ...errors import AppError
from ..surya import parse_surya_blocks
from ..textutil import squash
from .context import Ctx
from .ocr_blocks import format_blocks_text, merge_overlapping_blocks

log = logging.getLogger("pdfbrief.extract")

# 그림 읽기 모델이 '읽을 글자가 없다'고 답한 경우 (Surya 가 없을 때 쓰는 범용 비전 모델 대비)
_NO_TEXT = re.compile(r"^\s*\(?\s*없음\s*\)?\s*$|보이지 않습니다|포함되어 있지 않|확인할 수 없습니다|읽을 수 있는 (글자|텍스트)가 없")
_SURYA = re.compile(r"<\|[A-Za-z][A-Za-z0-9 _-]*\|>\s*<\|\d+\|>")       # Surya 출력 표시 (<|Table|><|x1|>…)


def clean_figure_text(t: str) -> str:
    """범용 비전 모델 답 정리: 마크다운 강조·글머리표·이스케이프를 걷어낸다 (마크다운 표는 화면이 표로 그리므로 유지).
    '글자 없음' 답은 빈 문자열."""
    if _NO_TEXT.search((t or "").strip()[:200]):
        return ""
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t or "")
    t = re.sub(r"^\s*[*•]\s+", "- ", t, flags=re.M)
    t = re.sub(r"\\([*_#\[\]()-])", r"\1", t)                      # 마크다운 이스케이프 \* → *
    return re.sub(r"\n{3,}", "\n\n", "\n".join(ln.rstrip() for ln in t.splitlines())).strip()


def read_figure(raw: str, rect: list[float], page_blocks: list[dict]) -> list[dict]:
    """그림 읽기 결과 → 그 자리에 넣을 블록들 (좌표는 쪽 기준 0~1000, rescued=True: 화면 '그림 판독' 표시).
    Surya 형식이면 종류별 블록(표는 마크다운), 아니면 글 한 덩어리. 쪽에 이미 있는 글과 같은 조각은 뺀다."""
    if _SURYA.search(raw or ""):
        kids = parse_surya_blocks(raw, rect)
    else:
        t = clean_figure_text(raw)
        kids = [{"type": "image", "text": t, "bbox": [round(v) for v in rect]}] if t else []
    seen = {squash(b.get("text")) for b in page_blocks if b.get("text")}
    out = []
    for k in kids:
        n = squash(k["text"])
        if n and n not in seen:
            seen.add(n)
            out.append({**k, "rescued": True})
    return merge_overlapping_blocks(out)


def fill_figures(ctx: Ctx, pages: list[dict]) -> None:
    """ctx.jobs 에 모아둔 그림을 한꺼번에 한 번씩 읽어 pages 의 블록에 채운다.
    그림 하나가 실패해도 추출 전체는 계속된다 (그 그림만 빈 채로). 끝나면 쪽마다 텍스트를 다시 만든다."""
    jobs = ctx.jobs
    filled = 0
    for k, job in enumerate(jobs):
        ctx.emit(k + 1, len(jobs), "figures")
        try:
            raw, name = ctx.ai.figure(job.png)
            ctx.used(name)
            kids = read_figure(raw, job.rect, job.page["blocks"])
        except AppError as e:
            log.warning("그림 읽기 실패 (%d/%d): %s", k + 1, len(jobs), e.detail or e)
            kids = []
        blocks = job.page["blocks"]
        at = next(i for i, b in enumerate(blocks) if b is job.block)
        if kids:
            filled += 1
            if job.page["source"] == "text_layer":
                job.page["ocr_regions"] += 1
            if job.block.get("whole"):                         # 쪽 전체 다시 읽기: Surya 블록을 그대로 (쪽 기준 좌표)
                blocks[at:at + 1] = kids
            else:                                              # 그림 블록은 남겨 그 안의 글을 담고, 표는 바로 뒤 표 블록으로
                texts = [k["text"] for k in kids if k["type"] != "table"]
                keep = [job.block] if texts else []
                if texts:
                    job.block.update(text="\n".join(texts), rescued=True)
                blocks[at:at + 1] = keep + [k for k in kids if k["type"] == "table"]
        elif job.block.get("whole"):
            del blocks[at]                                     # 쪽 전체 다시 읽기가 아무것도 못 찾음 → 자리표시 제거
    for p in pages:
        if p.get("blocks"):
            for b in p["blocks"]:
                b.pop("whole", None)
            p["text"] = format_blocks_text(p["blocks"])
    if jobs:
        log.info("figure fill jobs=%d filled=%d", len(jobs), filled)
