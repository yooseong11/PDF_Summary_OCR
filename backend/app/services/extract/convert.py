"""HWP·Office → PDF 변환 분기. 변환한 뒤에는 PDF 경로로 같이 처리한다."""
from __future__ import annotations

from collections.abc import Callable

from .. import hwp, office


def to_pdf_bytes(data: bytes, kind: str, cfg: dict, emit: Callable[[int, int, str], None]) -> tuple[bytes, str, bytes | None]:
    """(처리할 바이트, 처리할 종류, 변환 PDF). hwp·office 는 PDF 로 바꿔 kind 를 'pdf' 로 돌려주고 변환본도 함께 준다
    (원본 kind 는 호출자가 보관 — 변환본은 미리보기용으로 원본 옆에 저장). pdf·image 는 그대로, 변환본은 None."""
    if kind == "hwp":
        emit(0, 0, "convert")
        # HWP/HWPX → PDF. HWPX 는 ZIP 이라 'PK' 로 구별
        pdf, _manifest = hwp.to_pdf(data, ".hwpx" if data[:2] == b"PK" else ".hwp", cfg)
        return pdf, "pdf", pdf
    if kind == "office":
        emit(0, 0, "convert")
        # 종류(docx/xlsx/pptx/doc/xls/ppt)는 내용으로 판별. 변환 전에 글꼴을 보편 한글 글꼴로 통일.
        pdf, _manifest = office.to_pdf(data, office.sniff_suffix(data), cfg)
        return pdf, "pdf", pdf
    return data, kind, None
