"""쪽 읽기: PDF(텍스트 레이어 우선, 필요한 곳만 OCR)와 이미지(전부 OCR).

그림 읽기 대상은 ctx.jobs 에 모아 두고, 모든 쪽을 처리한 뒤 figures.fill_figures 가 한꺼번에 읽는다.
"""
from __future__ import annotations

import io
import logging
from functools import partial

import pymupdf
from PIL import Image, ImageOps, UnidentifiedImageError

from ...errors import ExtractFailed, TooManyPages
from . import geometry
from .text import pdf_layout
from .context import Ctx, FigJob
from .ocr.blocks import clean_ocr_text, format_blocks_text, parse_ocr_blocks, uncovered_ink

log = logging.getLogger("pdfbrief.extract")


def png_bytes(img: Image.Image, max_side: int) -> bytes:
    img = ImageOps.exif_transpose(img).convert("RGB")
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _pdf_crop(ctx: Ctx, page: pymupdf.Page, box) -> tuple[bytes, list[float]]:
    """PDF 쪽의 box(0~1000) 영역을 잘라 (PNG, 실제로 자른 범위 0~1000)."""
    r, rect = pdf_layout.box_rect(page, box, ctx.pad)
    return pdf_layout.render_region(page, r, ctx.max_side, ctx.crop_dpi), rect


def _image_crop(ctx: Ctx, frame: Image.Image, box) -> tuple[bytes, list[float]]:
    """이미지 프레임의 box(0~1000) 영역을 잘라 (PNG, 실제로 자른 범위 0~1000)."""
    w, h = frame.size
    f = geometry.pad_box(box, ctx.pad)
    part = frame.crop((int(w * f[0]), int(h * f[1]), int(w * f[2]), int(h * f[3])))
    return png_bytes(part, ctx.max_side), [v * 1000 for v in f]


def ocr_page(ctx: Ctx, pg: dict, img: Image.Image, crop) -> None:
    """쪽 전체 OCR → pg 에 blocks·text. 내용이 빈 큰 블록(그래프·도표 — 종류 무관)은 잘라서 그림 읽기 대기열로.
    OCR 블록 밖에 잉크가 많이 남으면(모델이 그래프를 아예 건너뜀) 쪽 전체를 그림 읽기로 한 번 더.
    crop(box) → (PNG, 실제로 자른 범위 0~1000)."""
    png = png_bytes(img, ctx.max_side)
    raw, name = ctx.ai.ocr(png)
    ctx.used(name)
    blocks = parse_ocr_blocks(raw)
    pg["blocks"], pg["text"] = blocks, clean_ocr_text(raw)
    if not blocks or not ctx.fig_on:
        return
    n, empties = 0, []
    for b in blocks:
        box = b["bbox"]
        if b["text"] or not box:
            continue
        empties.append(b["type"])
        if (box[2] - box[0]) * (box[3] - box[1]) / 1e6 >= ctx.fig_min and n < ctx.fig_max:
            ctx.jobs.append(FigJob(pg, b, *crop(box)))
            n += 1
    miss = uncovered_ink(img, [b["bbox"] for b in blocks if b["bbox"]])
    log.info("ocr blocks=%d 빈블록=%s 그림읽기=%d 블록밖잉크=%.0f%%", len(blocks), ",".join(empties) or "-", n, miss * 100)
    if miss >= ctx.fig_uncovered:
        whole = {"type": "image", "text": "", "bbox": None, "whole": True}
        blocks.append(whole)
        ctx.jobs.append(FigJob(pg, whole, png, [0.0, 0.0, 1000.0, 1000.0]))


def read_pdf(ctx: Ctx, data: bytes, cfg: dict, image_ocr: bool | None) -> list[dict]:
    """PDF 바이트 → 쪽별 결과. 암호 PDF·열 수 없는 PDF·쪽수 초과는 ExtractFailed·TooManyPages."""
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as e:
        raise ExtractFailed(f"PDF 를 열 수 없음: {e}") from e
    pages: list[dict] = []
    with doc:
        if doc.needs_pass:
            raise ExtractFailed("암호가 걸린 PDF")
        if doc.page_count > ctx.max_pages:                   # 일부만 처리하지 않는다 (HWP 는 변환본 쪽수 기준)
            raise TooManyPages(doc.page_count, ctx.max_pages)
        st = pdf_layout.settings(cfg, image_ocr)
        repeats = pdf_layout.image_repeats(doc)
        total = doc.page_count
        for page in doc:
            i = page.number
            plan = pdf_layout.plan_page(page, repeats, st)
            if plan.mode == "ocr_page":
                ctx.emit(i + 1, total, "ocr")
                pix = page.get_pixmap(dpi=ctx.dpi)
                img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                pg = {"page_no": i + 1, "source": "ocr"}
                ocr_page(ctx, pg, img, partial(_pdf_crop, ctx, page))
                pages.append(pg)
                continue
            ctx.emit(i + 1, total, "text")
            pg = {"page_no": i + 1, "text": plan.text, "source": "text_layer", "blocks": plan.blocks,
                  "ocr_regions": 0, "blank": plan.mode == "blank"}
            for b in plan.blocks or []:
                if b.pop("region", False):                    # '그림 속 글자도 읽기': 그래프 영역 → 그림 읽기
                    ctx.jobs.append(FigJob(pg, b, *_pdf_crop(ctx, page, b["bbox"])))
            if plan.blocks:
                pg["text"] = format_blocks_text(plan.blocks)
            pages.append(pg)
    return pages


def read_images(ctx: Ctx, data: bytes) -> list[dict]:
    """이미지(여러 장짜리 TIFF 는 장마다 한 쪽) 바이트 → 쪽별 OCR 결과."""
    try:
        im = Image.open(io.BytesIO(data))
    except (UnidentifiedImageError, OSError) as e:
        raise ExtractFailed(f"이미지를 열 수 없음: {e}") from e
    n = getattr(im, "n_frames", 1)
    if n > ctx.max_pages:
        raise TooManyPages(n, ctx.max_pages)
    pages: list[dict] = []
    for i in range(n):
        ctx.emit(i + 1, n, "ocr")
        im.seek(i)
        frame = ImageOps.exif_transpose(im.copy()).convert("RGB")
        pg = {"page_no": i + 1, "source": "ocr"}
        ocr_page(ctx, pg, frame, partial(_image_crop, ctx, frame))
        pages.append(pg)
    return pages
