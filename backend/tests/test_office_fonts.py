"""Office 변환 전 글꼴 통일 (한글 깨짐 방지) — 실제 soffice·시스템 글꼴 없이 확인."""
from __future__ import annotations

import io
import zipfile

from app.services.extract.inputs import office, office_fonts
from test_office import _office_xml_bytes, _stub_bin

FONT = "Apple SD Gothic Neo"

DOCX_XML = (
    '<w:document><w:r><w:rPr><w:rFonts w:ascii="나눔스퀘어" w:eastAsia="맑은 고딕" w:hAnsi="나눔스퀘어"'
    ' w:asciiTheme="minorHAnsi" w:eastAsiaTheme="minorEastAsia"/></w:rPr></w:r>'
    '<w:r><w:rPr><w:rFonts w:ascii="Symbol" w:hAnsi="Symbol" w:hint="default"/></w:rPr></w:r>'
    '<w:r><w:rPr><w:rFonts w:hint="eastAsia"/></w:rPr></w:r></w:document>'
)
THEME_XML = ('<a:theme><a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/>'
             '<a:font script="Hang" typeface="맑은 고딕"/></a:minorFont>'
             '<a:buFont typeface="Wingdings"/><a:sym typeface="Wingdings"/></a:theme>')


def _zip(parts: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in parts.items():
            z.writestr(name, body)
    return buf.getvalue()


def _read(data: bytes, name: str) -> str:
    return zipfile.ZipFile(io.BytesIO(data)).read(name).decode()


# ---------------------------------------------------------------- 글꼴 이름 바꾸기
def test_docx_fonts_all_replaced_theme_refs_removed():
    out = office_fonts.rewrite_xml(DOCX_XML, FONT)
    assert "나눔스퀘어" not in out and "맑은 고딕" not in out
    assert "Theme=" not in out                                   # 테마 참조가 남으면 테마 글꼴이 이김
    assert 'w:ascii="Symbol"' in out                             # 기호 글꼴(글머리표)은 그대로
    assert out.count(f'w:eastAsia="{FONT}"') == 3                # 한글용 eastAsia 가 없던 곳에도 넣음


def test_theme_fonts_replaced_but_symbol_kept():
    out = office_fonts.rewrite_xml(THEME_XML, FONT)
    assert f'<a:latin typeface="{FONT}"/>' in out and f'<a:font script="Hang" typeface="{FONT}"/>' in out
    assert f'<a:ea typeface="{FONT}"/>' in out
    assert '<a:sym typeface="Wingdings"/>' in out                # a:sym 은 대상 아님, Wingdings 도 기호라 유지


def test_xlsx_cell_and_rich_text_fonts_only_under_xl():
    styles = '<fonts><font><sz val="11"/><name val="맑은 고딕"/></font></fonts>'
    shared = '<si><r><rPr><rFont val="나눔고딕"/></rPr><t>가</t></r></si>'
    data = office_fonts.rewrite_ooxml(_zip({"xl/styles.xml": styles, "xl/sharedStrings.xml": shared,
                                            "docProps/app.xml": '<name val="그대로"/>'}), FONT)
    assert f'<name val="{FONT}"/>' in _read(data, "xl/styles.xml")
    assert f'<rFont val="{FONT}"/>' in _read(data, "xl/sharedStrings.xml")
    assert '<name val="그대로"/>' in _read(data, "docProps/app.xml")


def test_pptx_slide_fonts_and_zip_kept_intact():
    slide = '<p:sld><a:rPr><a:latin typeface="나눔스퀘어 ExtraBold"/><a:ea typeface="나눔스퀘어 ExtraBold"/></a:rPr></p:sld>'
    src = _zip({"[Content_Types].xml": "<Types/>", "ppt/presentation.xml": "<p/>",
                "ppt/slides/slide1.xml": slide, "ppt/media/image1.png": b"\x89PNG\x00\xff"})
    out = office_fonts.rewrite_ooxml(src, FONT)
    z = zipfile.ZipFile(io.BytesIO(out))
    assert z.namelist() == zipfile.ZipFile(io.BytesIO(src)).namelist()          # 부품 순서 유지
    assert z.read("ppt/media/image1.png") == b"\x89PNG\x00\xff"                 # XML 아닌 부품은 그대로
    assert "나눔스퀘어" not in z.read("ppt/slides/slide1.xml").decode()


def test_font_name_is_xml_escaped():
    assert 'typeface="A&amp;B"' in office_fonts.rewrite_xml('<a:latin typeface="x"/>', "A&B")


# ---------------------------------------------------------------- 글꼴 고르기
def test_pick_font_first_installed_candidate(monkeypatch, tmp_path):
    f = tmp_path / "AppleSDGothicNeo.ttc"
    monkeypatch.setattr(office_fonts, "installed_families", lambda: {"applesdgothicneo": (f,), "nanumgothic": ()})
    assert office_fonts.pick_font({"office": {"fonts": ["Malgun Gothic", "Apple SD Gothic Neo", "NanumGothic"]}}) == (FONT, (f,))


def test_pick_font_none_when_no_candidate(monkeypatch):
    monkeypatch.setattr(office_fonts, "installed_families", lambda: {"arial": ()})
    assert office_fonts.pick_font({}) is None


# ---------------------------------------------------------------- 종류 판별
def test_sniff_suffix_from_content():
    assert office.sniff_suffix(_office_xml_bytes("xl/workbook.xml")) == ".xlsx"
    assert office.sniff_suffix(_office_xml_bytes("ppt/presentation.xml")) == ".pptx"
    ole = bytes.fromhex("D0CF11E0A1B11AE1") + bytes(64)
    assert office.sniff_suffix(ole + "WordDocument".encode("utf-16-le")) == ".doc"
    assert office.sniff_suffix(ole + "Workbook".encode("utf-16-le")) == ".xls"
    assert office.sniff_suffix(ole + "PowerPoint Document".encode("utf-16-le")) == ".ppt"
    assert office.sniff_suffix(ole, ".doc") == ".doc"                           # 모르면 넘겨받은 값


# ---------------------------------------------------------------- 변환 흐름 (가짜 soffice)
def _with_font(monkeypatch, tmp_path):
    font_file = tmp_path / "AppleSDGothicNeo.ttc"
    font_file.write_bytes(b"fake font")
    monkeypatch.setattr(office_fonts, "installed_families", lambda: {"applesdgothicneo": (font_file,)})
    return font_file


def test_to_pdf_rewrites_fonts_and_puts_font_in_profile(tmp_path, monkeypatch):
    _with_font(monkeypatch, tmp_path)
    stub = _stub_bin(tmp_path, monkeypatch)
    docx = _zip({"word/document.xml": DOCX_XML})
    pdf, meta = office.to_pdf(docx, ".docx", {"office": {"bin": stub, "fonts": [FONT]}})
    assert pdf.startswith(b"%PDF-") and meta == {"font": FONT}
    seen = tmp_path / "seen"
    sent = (seen / "pdf-input.docx").read_bytes()                               # soffice 가 받은 파일
    assert "나눔스퀘어" not in _read(sent, "word/document.xml")
    assert "AppleSDGothicNeo.ttc" in (seen / "fonts.txt").read_text()            # 프로필 user/fonts 에 글꼴


def test_to_pdf_legacy_doc_goes_through_ooxml_first(tmp_path, monkeypatch):
    _with_font(monkeypatch, tmp_path)
    stub = _stub_bin(tmp_path, monkeypatch)
    doc = bytes.fromhex("D0CF11E0A1B11AE1") + bytes(64) + "WordDocument".encode("utf-16-le")
    pdf, _ = office.to_pdf(doc, ".doc", {"office": {"bin": stub}})
    assert pdf.startswith(b"%PDF-")
    seen = sorted(p.name for p in (tmp_path / "seen").iterdir())
    assert "docx-input.doc" in seen                                              # 1차: doc → docx
    assert any(n.startswith("pdf-") and n.endswith(".docx") for n in seen)       # 2차: (글꼴 바꾼) docx → pdf


def test_to_pdf_without_font_sends_original(tmp_path, monkeypatch):
    monkeypatch.setattr(office_fonts, "installed_families", lambda: {})       # 설치된 한글 글꼴 없음
    stub = _stub_bin(tmp_path, monkeypatch)
    docx = _zip({"word/document.xml": DOCX_XML})
    _, meta = office.to_pdf(docx, ".docx", {"office": {"bin": stub}})
    assert meta == {"font": None}
    assert (tmp_path / "seen" / "pdf-input.docx").read_bytes() == docx          # 원본 그대로, 1회 변환
