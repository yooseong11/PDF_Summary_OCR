"""업로드 검증 + 텍스트 추출 (FR-01, FR-03, FR-04, NFR-06).

PDF: 쪽마다 구조를 분석해(pdf_layout) 텍스트 레이어를 먼저 쓰고(FR-03), OCR(FR-04)은 필요한 곳에만 —
     글자 없는 스캔·인포그래픽 쪽은 쪽 전체, 글자가 있는 쪽은 큰 그림 영역만('그림 속 글자도 읽기'), 빈 쪽은 건너뜀.
이미지(PNG/JPEG/TIFF): 전부 OCR. 여러 장짜리 TIFF 는 장마다 한 페이지.
HWP/HWPX: rhwp 로 PDF 변환 뒤 PDF 경로로 처리 (추출 결과는 변환본 기준).
Office(docx/xlsx/pptx/doc/xls/ppt): LibreOffice 로 PDF 변환 뒤 PDF 경로로 처리.

결과는 쪽마다 블록 [{type, text, bbox(0~1000)}] (화면의 종류 표시·표·미리보기 겹쳐 보기)과,
블록을 '[종류] 내용' 으로 이은 text (요약·검색용). 블록이 없는 쪽(빈 쪽·레이아웃 없는 OCR)은 blocks=None.
그림 읽기(ARCHITECTURE D15·D17): OCR 이 내용 없이 남긴 큰 블록·그림 영역을 잘라 ai.figure(Surya)로 한 번씩 읽는다.
모든 쪽을 처리한 뒤 한꺼번에 (llama-server 동시 1개 → 모델 전환 1번).

구성 (이 파일은 흐름만):
  inputs/  validation 업로드 검증 · convert HWP·Office → PDF 분기 · hwp·office·office_fonts 변환기
  text/    pdf_layout PDF 텍스트 레이어·표 (_tables_child: 표 탐색 격리 자식 프로세스)
  ocr/     blocks OCR 결과 정리·병합 · surya Surya 출력 파서 · figures 그림 읽기 채우기
  readers  PDF·이미지 쪽 읽기·OCR 흐름   context  설정·진행 상태 (Ctx)   geometry  상자 계산
"""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import NamedTuple

from ...errors import AppError, ExtractFailed
from ..ai import AIService
from . import readers
from .context import Ctx
from .inputs import convert
from .inputs.validation import SIGNATURES, validate
from .ocr import figures
from .ocr.blocks import clean_ocr_text, format_blocks_text, merge_overlapping_blocks, parse_ocr_blocks, uncovered_ink
from .ocr.figures import clean_figure_text, read_figure

__all__ = ["Extracted", "SIGNATURES", "clean_figure_text", "clean_ocr_text", "extract", "format_blocks_text",
           "merge_overlapping_blocks", "parse_ocr_blocks", "preview_path", "read_figure", "uncovered_ink", "validate"]

log = logging.getLogger("pdfbrief.extract")


class Extracted(NamedTuple):
    pages: list[dict]               # [{page_no, text, source, blocks, ...}] (blocks: 없으면 None)
    ocr_model: str | None           # 실제 쓴 OCR·그림 읽기 모델 (' + ' 로 이음, OCR 이 없으면 None)
    took: float                     # 소요 초 (HWP 는 변환 시간 포함)
    converted_pdf: bytes | None     # HWP/HWPX·Office 를 변환한 PDF — 미리보기용으로 원본 옆에 저장 (그 외 None)


def preview_path(stored_path: str | Path, file_type: str) -> Path:
    """화면 미리보기에 쓸 파일. HWP·Office 는 원본 옆의 변환 PDF 사이드카 (<uuid>.hwp → <uuid>.pdf)."""
    p = Path(stored_path)
    return p.with_suffix(".pdf") if file_type in ("hwp", "office") else p


def extract(data: bytes, kind: str, ai: AIService, cfg: dict, image_ocr: bool | None = None,
            on_progress=None) -> Extracted:
    """페이지별 텍스트 추출. HWP·Office 는 PDF 로 바꿔 같은 경로로 처리하고 변환본을 돌려준다.
    image_ocr: 글자가 있는 쪽의 그림도 읽을지 (None 이면 config extract.image_ocr.enabled)
    on_progress: 진행 콜백 {"page", "pages", "step"} — step: convert|text|ocr|figures (figures 는 page/pages 가 그림 번호)"""
    ctx = Ctx.from_cfg(cfg, ai, on_progress)
    t0 = time.perf_counter()
    converted = None
    try:
        data, kind, converted = convert.to_pdf_bytes(data, kind, cfg, ctx.emit)
        pages = readers.read_pdf(ctx, data, cfg, image_ocr) if kind == "pdf" else readers.read_images(ctx, data)
        figures.fill_figures(ctx, pages)         # 그림 읽기: 모아둔 그림을 한꺼번에 한 번씩
    except AppError:
        raise
    except Exception as e:
        log.exception("extract failed")
        raise ExtractFailed(str(e)) from e

    if not pages or not any(p["text"].strip() for p in pages):
        raise ExtractFailed("추출된 텍스트가 없음")
    return Extracted(pages, " + ".join(ctx.models) or None, time.perf_counter() - t0, converted)
