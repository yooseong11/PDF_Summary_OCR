"""업로드 검증 + 텍스트 추출 (FR-01, FR-03, FR-04, NFR-06).

PDF: 페이지마다 텍스트 레이어를 먼저 읽고(FR-03), 글자가 거의 없는 스캔 페이지만 OCR(FR-04).
이미지(PNG/JPEG/TIFF): 전부 OCR. 여러 장짜리 TIFF 는 장마다 한 페이지.
HWP/HWPX: rhwp 로 PDF 변환 뒤 PDF 경로로 처리 (추출 결과는 변환본 기준).
"""
from __future__ import annotations

import io
import logging
import re
import time
import zipfile
from pathlib import Path
from typing import NamedTuple

import pymupdf
from PIL import Image, ImageOps, UnidentifiedImageError

from ..errors import AppError, ExtractFailed, FileTooLarge, InvalidFileType, TooManyPages
from .ai import AIService
from .hwp import to_pdf

log = logging.getLogger("pdfbrief.extract")

# 파일 서명(매직 바이트) — 확장자만 바꾼 파일을 막는다 (NFR-06)
SIGNATURES = {
    ".pdf": [b"%PDF-"],
    ".png": [b"\x89PNG\r\n\x1a\n"],
    ".jpg": [b"\xff\xd8\xff"],
    ".jpeg": [b"\xff\xd8\xff"],
    ".tif": [b"II*\x00", b"MM\x00*"],
    ".tiff": [b"II*\x00", b"MM\x00*"],
    ".hwp": [b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"],   # HWP 5.0 = OLE 복합 문서
    ".hwpx": [b"PK\x03\x04"],                        # HWPX = ZIP (내부는 _is_hwpx 로 2차 확인)
}


def _is_hwpx(data: bytes) -> bool:
    """ZIP 안에 HWPX 표시(mimetype + Contents/content.hpf)가 있는지 (실샘플 확인)."""
    try:
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    except zipfile.BadZipFile:
        return False
    return "mimetype" in names and any("content.hpf" in n for n in names)


def validate(data: bytes, filename: str, cfg: dict) -> str:
    """통과하면 'pdf' | 'image' | 'hwp' 반환."""
    up = cfg.get("upload", {})
    ext = Path(filename).suffix.lower()
    if ext not in up.get("allowed_exts", list(SIGNATURES)):
        raise InvalidFileType(f"허용되지 않은 확장자: {ext or '(없음)'}")
    max_mb = float(up.get("max_mb", 20))
    if len(data) > max_mb * 1024 * 1024:
        raise FileTooLarge(f"{len(data) / 2**20:.1f}MB > {max_mb:g}MB", message=f"파일 크기는 {max_mb:g}MB 이하여야 합니다.")
    if not len(data):
        raise InvalidFileType("빈 파일")
    head = data[:16]
    sig = SIGNATURES.get(ext, [])
    # PDF 는 앞부분에 쓰레기 바이트가 조금 붙는 경우가 있어 첫 1KB 안에서 찾는다
    ok = any(data[:1024].find(s) >= 0 for s in sig) if ext == ".pdf" else any(head.startswith(s) for s in sig)
    if not ok:
        raise InvalidFileType(f"파일 내용이 {ext} 형식이 아님 (서명 불일치)")
    if ext == ".hwpx" and not _is_hwpx(data):
        raise InvalidFileType("HWPX 표시(zip)가 아님 (내부 구조 불일치)")
    return "pdf" if ext == ".pdf" else ("hwp" if ext in (".hwp", ".hwpx") else "image")


# --------------------------------------------------------------- OCR 결과 정리
_REF = re.compile(r"<\|ref\|>.*?<\|/ref\|>", re.S)
_DET = re.compile(r"<\|det\|>.*?<\|/det\|>", re.S)
_BLOCK = re.compile(r"<BLOCK>\s*[A-Za-z_]+\s*\[[^\]]*\]\s*(<FORK>)?")
_TAGS = re.compile(r"<\|[^|>]*\|>|</?(PAGE|BLOCK|FORK)>")


def clean_ocr_text(raw: str) -> str:
    """OCR 모델의 레이아웃 표시(블록 종류·좌표·특수 토큰)를 지우고 줄바꿈은 유지."""
    t = _REF.sub("", raw or "")
    t = _DET.sub("", t)
    t = _BLOCK.sub("", t)
    t = _TAGS.sub("", t)
    lines = [ln.rstrip() for ln in t.splitlines()]
    t = "\n".join(lines).strip()
    return re.sub(r"\n{3,}", "\n\n", t)


def _png(img: Image.Image, max_side: int) -> bytes:
    img = ImageOps.exif_transpose(img).convert("RGB")
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class Extracted(NamedTuple):
    pages: list[dict]               # [{page_no, text, source}]
    ocr_model: str | None           # 실제 쓴 OCR 모델 (OCR 쪽이 없으면 None)
    took: float                     # 소요 초 (HWP 는 변환 시간 포함)
    converted_pdf: bytes | None     # HWP/HWPX 를 변환한 PDF — 미리보기용으로 원본 옆에 저장 (그 외 None)


def preview_path(stored_path: str | Path, file_type: str) -> Path:
    """화면 미리보기에 쓸 파일. HWP 는 원본 옆의 변환 PDF 사이드카 (<uuid>.hwp → <uuid>.pdf)."""
    p = Path(stored_path)
    return p.with_suffix(".pdf") if file_type == "hwp" else p


def extract(data: bytes, kind: str, ai: AIService, cfg: dict, report=lambda **state: None) -> Extracted:
    """페이지별 텍스트 추출. HWP 는 PDF 로 바꿔 같은 경로로 처리하고 변환본을 돌려준다."""
    ex = cfg.get("extract", {})
    min_chars = int(ex.get("min_text_chars", 20))
    dpi, max_side, max_pages = int(ex.get("render_dpi", 150)), int(ex.get("max_side", 1600)), int(ex.get("max_pages", 300))
    t0 = time.perf_counter()
    pages: list[dict] = []
    ocr_model = None
    converted = None

    def run_ocr(png: bytes) -> str:
        nonlocal ocr_model
        text, ocr_model = ai.ocr(png)
        return clean_ocr_text(text)

    try:
        if kind == "hwp":
            # HWP/HWPX → PDF 바이트로 바꾼 뒤 아래 PDF 경로로 처리. 원본 kind 는 호출자가 보관.
            report(phase="converting")
            data, _manifest = to_pdf(data, ".hwpx" if data[:2] == b"PK" else ".hwp", cfg)
            converted, kind = data, "pdf"
        if kind == "pdf":
            try:
                doc = pymupdf.open(stream=data, filetype="pdf")
            except Exception as e:
                raise ExtractFailed(f"PDF 를 열 수 없음: {e}") from e
            with doc:
                if doc.needs_pass:
                    raise ExtractFailed("암호가 걸린 PDF")
                if doc.page_count > max_pages:                   # 일부만 처리하지 않는다 (HWP 는 변환본 쪽수 기준)
                    raise TooManyPages(doc.page_count, max_pages)
                for page in doc:
                    i = page.number
                    report(phase="analyzing", page=i + 1, total=doc.page_count)
                    text = page.get_text("text").strip()
                    if len(re.sub(r"\s", "", text)) >= min_chars:
                        pages.append({"page_no": i + 1, "text": text, "source": "text_layer"})
                        continue
                    report(phase="ocr", page=i + 1, total=doc.page_count)
                    pix = page.get_pixmap(dpi=dpi)
                    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                    pages.append({"page_no": i + 1, "text": run_ocr(_png(img, max_side)), "source": "ocr"})
        else:
            try:
                im = Image.open(io.BytesIO(data))
            except (UnidentifiedImageError, OSError) as e:
                raise ExtractFailed(f"이미지를 열 수 없음: {e}") from e
            n = getattr(im, "n_frames", 1)
            if n > max_pages:
                raise TooManyPages(n, max_pages)
            for i in range(n):
                report(phase="ocr", page=i + 1, total=n)
                im.seek(i)
                pages.append({"page_no": i + 1, "text": run_ocr(_png(im.copy(), max_side)), "source": "ocr"})
    except AppError:
        raise
    except Exception as e:
        log.exception("extract failed")
        raise ExtractFailed(str(e)) from e

    if not pages or not any(p["text"].strip() for p in pages):
        raise ExtractFailed("추출된 텍스트가 없음")
    return Extracted(pages, ocr_model, time.perf_counter() - t0, converted)
