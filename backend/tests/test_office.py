"""Office(docx/xlsx/pptx/doc/xls/ppt) 업로드 연결 테스트 (검증·변환 배관).

- validate/to_pdf/extract 테스트는 DB 없이 돈다.
- API 업로드 테스트는 make_client 를 쓰므로 DB 없으면 자동 스킵 (conftest).
- 실제 soffice 없이 스텁으로 돈다.
"""
from __future__ import annotations

import io
import zipfile

import pymupdf
import pytest

from app.errors import ExtractFailed, InvalidFileType
from app.services import extract
from app.services.extract.inputs import office
from app.services.ai import FakeAI
from conftest import upload

OLE = bytes.fromhex("D0CF11E0A1B11AE1")      # 구형 Office = OLE 복합 문서
STUB_TEXT = "stub converted office text layer passes the twenty chars rule"


def _office_xml_bytes(marker: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<t/>")
        z.writestr(marker, "<root/>")
    return buf.getvalue()


def _cfg(**kw):
    base = {"upload": {"allowed_exts": [".pdf", ".png", ".docx", ".xlsx", ".pptx", ".doc", ".xls", ".ppt"],
                           "max_mb": 20}}
    base.update(kw)
    return base


def _stub_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), STUB_TEXT)
    return doc.tobytes()


def _stub_bin(tmp_path, monkeypatch, fail=False):
    """가짜 soffice: --convert-to 형식대로 출력 파일을 만든다 (pdf 는 미리 만든 PDF, 그 밖은 STUB_OOXML).
    받은 입력·프로필 글꼴 폴더를 STUB_SEEN 폴더에 남겨 테스트가 확인할 수 있게 한다."""
    pdf = tmp_path / "stub.pdf"
    pdf.write_bytes(_stub_pdf_bytes())
    ooxml = tmp_path / "stub_ooxml.docx"
    ooxml.write_bytes(_office_xml_bytes("word/document.xml"))
    seen = tmp_path / "seen"
    seen.mkdir(exist_ok=True)
    sh = tmp_path / "soffice"
    sh.write_text('#!/bin/sh\nif [ "$STUB_FAIL" = "1" ]; then echo "stub boom" >&2; exit 1; fi\n'
                  'outdir=""; target=""; profile=""; prev=""\n'
                  'for a in "$@"; do\n'
                  '  case "$a" in -env:UserInstallation=file://*) profile="${a#-env:UserInstallation=file://}";; esac\n'
                  '  if [ "$prev" = "--outdir" ]; then outdir="$a"; fi\n'
                  '  if [ "$prev" = "--convert-to" ]; then target="$a"; fi\n'
                  '  prev="$a"\n'
                  'done\n'
                  'base=$(basename "$prev"); stem=${base%.*}\n'
                  'cp "$prev" "$STUB_SEEN/$target-$base"\n'
                  'ls "$profile/user/fonts" > "$STUB_SEEN/fonts.txt" 2>/dev/null\n'
                  'if [ "$target" = "pdf" ]; then cp "$STUB_PDF" "$outdir/$stem.pdf"; else cp "$STUB_OOXML" "$outdir/$stem.$target"; fi\n')
    sh.chmod(0o755)
    monkeypatch.setenv("STUB_PDF", str(pdf))
    monkeypatch.setenv("STUB_OOXML", str(ooxml))
    monkeypatch.setenv("STUB_SEEN", str(seen))
    monkeypatch.setenv("STUB_FAIL", "1" if fail else "0")
    return str(sh)


@pytest.fixture(autouse=True)
def _no_system_fonts(monkeypatch):
    """기본은 '설치된 한글 글꼴 없음' (PC 마다 결과가 달라지지 않게). 글꼴 테스트는 직접 바꾼다."""
    monkeypatch.setattr("app.services.extract.inputs.office_fonts.installed_families", lambda: {})


# ---------------------------------------------------------------- 검증
def test_validate_office_xml_kinds():
    assert extract.validate(_office_xml_bytes("word/document.xml"), "보고서.docx", _cfg()) == "office"
    assert extract.validate(_office_xml_bytes("xl/workbook.xml"), "결산.xlsx", _cfg()) == "office"
    assert extract.validate(_office_xml_bytes("ppt/presentation.xml"), "발표.pptx", _cfg()) == "office"


def test_validate_legacy_office_kinds():
    for name in ("보고서.doc", "결산.xls", "발표.ppt"):
        assert extract.validate(OLE + bytes(100), name, _cfg()) == "office"


def test_validate_office_bad_signature():
    with pytest.raises(InvalidFileType):
        extract.validate(b"\x89PNG\r\n\x1a\n" + bytes(100), "가짜.docx", _cfg())


def test_validate_office_swapped_zip():
    with pytest.raises(InvalidFileType):   # xlsx 내용을 docx 라고 주장
        extract.validate(_office_xml_bytes("xl/workbook.xml"), "가짜.docx", _cfg())


# ---------------------------------------------------------------- 변환
def test_office_to_pdf_ok(tmp_path, monkeypatch):
    out, _ = office.to_pdf(_office_xml_bytes("word/document.xml"), ".docx",
                           {"office": {"bin": _stub_bin(tmp_path, monkeypatch)}})
    assert out.startswith(b"%PDF-")


def test_office_to_pdf_fail(tmp_path, monkeypatch):
    with pytest.raises(ExtractFailed):
        office.to_pdf(_office_xml_bytes("word/document.xml"), ".docx",
                      {"office": {"bin": _stub_bin(tmp_path, monkeypatch, fail=True)}})


def test_office_find_bin_missing(monkeypatch):
    monkeypatch.delenv("OFFICE_BIN", raising=False)
    monkeypatch.setattr("app.services.extract.inputs.office.find_soffice", lambda: None)
    monkeypatch.setattr("shutil.which", lambda *a, **k: None)
    with pytest.raises(ExtractFailed):
        office.find_bin({})
    assert office.available({})[0] is False


def test_extract_docx_uses_converted_text_layer(tmp_path, monkeypatch):
    pages, ocr_model, _, converted = extract.extract(
        _office_xml_bytes("word/document.xml"), "office", FakeAI(),
        {"office": {"bin": _stub_bin(tmp_path, monkeypatch)}})
    assert STUB_TEXT in pages[0]["text"] and pages[0]["source"] == "text_layer" and ocr_model is None
    assert converted is not None and converted.startswith(b"%PDF-")   # 미리보기용 변환본


# ---------------------------------------------------------------- API (DB 필요)
def test_upload_docx_saves_office_kind(make_client, tmp_path, monkeypatch):
    stub = _stub_bin(tmp_path, monkeypatch)
    with make_client(patch={"office": {"bin": stub}}) as c:
        r = upload(c, _office_xml_bytes("word/document.xml"), "보고서.docx")
        assert r.status_code == 200, r.text
        doc_id = r.json()["document_id"]
        detail = c.get(f"/api/documents/{doc_id}").json()
        assert detail["file_type"] == "office" and STUB_TEXT in detail["text"]
        f = c.get(f"/api/documents/{doc_id}/file")
        assert f.status_code == 200 and f.content.startswith(b"%PDF-")   # 변환 PDF 제공
        assert c.get("/api/config").json()["office"]["available"] is True
