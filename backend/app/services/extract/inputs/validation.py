"""업로드 검증 (NFR-06): 확장자·크기·파일 서명(매직 바이트)·ZIP 내부 구조."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

from .... import config
from ....errors import FileTooLarge, InvalidFileType
from . import office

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
    ".docx": [b"PK\x03\x04"],                        # Office Open XML = ZIP (내부는 _is_office_xml 로 2차 확인)
    ".xlsx": [b"PK\x03\x04"],
    ".pptx": [b"PK\x03\x04"],
    ".doc": [b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"],    # 구형 Office = OLE 복합 문서
    ".xls": [b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"],
    ".ppt": [b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"],
}


def _is_hwpx(data: bytes) -> bool:
    """ZIP 안에 HWPX 표시(mimetype + Contents/content.hpf)가 있는지 (실샘플 확인)."""
    try:
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    except zipfile.BadZipFile:
        return False
    return "mimetype" in names and any("content.hpf" in n for n in names)


def _is_office_xml(data: bytes, ext: str) -> bool:
    """ZIP 안에 종류별 핵심 부품이 있는지 (docx/xlsx/pptx 서로 뒤바뀐 파일 판별)."""
    try:
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    except zipfile.BadZipFile:
        return False
    return office.OOXML_PARTS[ext] in names


def validate(data: bytes, filename: str, cfg: dict) -> str:
    """통과하면 'pdf' | 'image' | 'hwp' | 'office' 반환."""
    up = config.settings(cfg).upload
    ext = Path(filename).suffix.lower()
    if ext not in (up.allowed_exts if up.allowed_exts is not None else list(SIGNATURES)):
        raise InvalidFileType(f"허용되지 않은 확장자: {ext or '(없음)'}")
    max_mb = float(up.max_mb)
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
    if ext in office.OOXML_PARTS and not _is_office_xml(data, ext):
        raise InvalidFileType(f"{ext} 내부 구조가 아님 (다른 종류의 zip)")
    if ext == ".pdf":
        return "pdf"
    if ext in (".hwp", ".hwpx"):
        return "hwp"
    if ext in office.OFFICE_EXTS:
        return "office"
    return "image"
