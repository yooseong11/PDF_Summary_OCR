"""Office 문서 글꼴 통일 (PDF 변환 전, 한글 깨짐 방지).

문제: 문서가 지정한 글꼴(맑은 고딕·나눔스퀘어 등)이 변환하는 PC 에 없으면 LibreOffice 가 한글이 없는
서양 글꼴로 대신 찍어 변환 PDF 의 한글이 빈칸이 된다 (글자 값은 남아 추출·요약은 정상, 미리보기만 깨짐).

해결: 변환 전에 문서 안의 글꼴 이름을 모두 '이 PC 에 설치된 보편 한글 글꼴' 하나로 바꾸고,
그 글꼴 파일을 변환용 임시 프로필의 user/fonts 에 넣어 준다 — headless LibreOffice 는 시스템 글꼴을
보지 못하고 자체 번들 글꼴만 쓰는 경우가 있다 (2026-12-01 macOS 실측: 'Arial Unicode MS' 이름도 못 찾음).
- 글꼴은 config `office.fonts` 후보 중 설치된 첫 번째 (Windows 맑은 고딕 → macOS Apple SD Gothic Neo → 나눔고딕·Noto).
  하나도 없으면 바꾸지 않는다 (없는 글꼴로 바꾸면 똑같이 깨지므로).
- 대상은 OOXML(docx/xlsx/pptx) 의 XML 부품. 구형 doc/xls/ppt 는 office.to_pdf 가 먼저 OOXML 로 바꾼 뒤 여기로 온다.
- 기호 글꼴(Symbol·Wingdings 등)은 글머리 기호가 깨지지 않게 그대로 둔다.
"""
from __future__ import annotations

import io
import logging
import os
import platform
import re
import zipfile
from functools import lru_cache
from pathlib import Path

from .... import config

log = logging.getLogger("pdfbrief.office")

DEFAULT_FONTS = ["Malgun Gothic", "Apple SD Gothic Neo", "NanumGothic", "Noto Sans CJK KR", "Noto Sans KR"]
_SYMBOL = re.compile(r"symbol|wingdings|webdings|marlett|opensymbol|dingbat", re.I)

# docx: <w:rFonts w:ascii=".." w:hAnsi=".." w:eastAsia=".." w:cs=".."/> — 테마 참조(w:asciiTheme 등)는 지워 직접 지정이 이기게
_RFONTS = re.compile(r"<w:rFonts\b[^>]*?/?>")
_RFONTS_NAME = re.compile(r'\bw:(ascii|hAnsi|eastAsia|cs)="([^"]*)"')
_RFONTS_THEME = re.compile(r'\s+w:(?:ascii|hAnsi|eastAsia|cs)Theme="[^"]*"')
# DrawingML (pptx 본문, 모든 형식의 테마·차트): <a:latin typeface=".."/> <a:ea ../> <a:cs ../> <a:font script="Hang" ../>
_DRAWING = re.compile(r'(<a:(?:latin|ea|cs|font)\b[^>]*?\btypeface=")([^"]*)(")')
# xlsx: 셀 스타일 <name val=".."/>, 서식 있는 글자 <rFont val=".."/>
_XLSX = re.compile(r'(<(?:name|rFont)\s+val=")([^"]*)(")')


def _font_dirs() -> list[Path]:
    home = Path.home()
    system = platform.system()
    if system == "Darwin":
        return [Path("/System/Library/Fonts"), Path("/Library/Fonts"), home / "Library/Fonts"]
    if system == "Windows":
        win = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local")) / "Microsoft/Windows/Fonts"
        return [win, local]
    return [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), home / ".local/share/fonts", home / ".fonts"]


@lru_cache(maxsize=1)
def installed_families() -> dict[str, tuple[Path, ...]]:
    """이 PC 에 설치된 글꼴 {이름(소문자, 공백 제거): 파일들(굵게 등 포함)}. 처음 한 번만 훑는다."""
    from PIL import ImageFont

    names: dict[str, list[Path]] = {}
    for d in _font_dirs():
        if not d.is_dir():
            continue
        for p in d.rglob("*"):
            if p.suffix.lower() not in (".ttf", ".otf", ".ttc", ".otc"):
                continue
            try:
                family = ImageFont.truetype(str(p), 10).getname()[0]
            except Exception:                      # 읽을 수 없는 글꼴 파일은 건너뜀
                continue
            if family:
                names.setdefault(_key(family), []).append(p)
    return {k: tuple(v) for k, v in names.items()}


def _key(name: str) -> str:
    return re.sub(r"\s+", "", name).lower()


def pick_font(cfg: dict) -> tuple[str, tuple[Path, ...]] | None:
    """config office.fonts 후보 중 설치된 첫 번째 (이름, 글꼴 파일들). 없으면 None (글꼴을 바꾸지 않음)."""
    cands = config.settings(cfg).office.fonts or DEFAULT_FONTS
    have = installed_families()
    for c in cands:
        if _key(c) in have:
            return c, have[_key(c)]
    log.warning("office: 후보 한글 글꼴(%s)이 하나도 설치돼 있지 않아 글꼴을 바꾸지 않음 — 한글이 깨질 수 있음", ", ".join(cands))
    return None


def _xml_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")


def rewrite_xml(xml: str, font: str, xlsx: bool = False) -> str:
    """XML 한 부품의 글꼴 이름을 모두 font 로 (기호 글꼴 제외)."""
    f = _xml_escape(font)

    def rfonts(m: re.Match) -> str:
        tag = _RFONTS_THEME.sub("", m.group(0))
        tag = _RFONTS_NAME.sub(lambda a: a.group(0) if _SYMBOL.search(a.group(2)) else f'w:{a.group(1)}="{f}"', tag)
        if "w:eastAsia=" not in tag:               # 한글은 eastAsia 글꼴로 찍히므로 없으면 넣는다
            tag = tag.replace("<w:rFonts", f'<w:rFonts w:eastAsia="{f}"', 1)
        return tag

    def keep_symbol(m: re.Match) -> str:
        return m.group(0) if _SYMBOL.search(m.group(2)) else m.group(1) + f + m.group(3)

    xml = _RFONTS.sub(rfonts, xml)
    xml = _DRAWING.sub(keep_symbol, xml)
    if xlsx:
        xml = _XLSX.sub(keep_symbol, xml)
    return xml


def rewrite_ooxml(data: bytes, font: str) -> bytes:
    """docx/xlsx/pptx 바이트 → 모든 글꼴을 font 로 바꾼 바이트. 부품 순서·압축 방식은 그대로."""
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as dst:
        for info in src.infolist():
            raw = src.read(info.filename)
            if info.filename.endswith(".xml"):
                try:
                    text = raw.decode("utf-8")
                except UnicodeDecodeError:
                    text = None
                if text is not None:
                    raw = rewrite_xml(text, font, xlsx=info.filename.startswith("xl/")).encode("utf-8")
            dst.writestr(info, raw)
    return out.getvalue()


def install_into_profile(profile_dir: Path, files: tuple[Path, ...]) -> None:
    """변환용 임시 프로필의 user/fonts 에 글꼴 파일을 넣는다 (링크, 안 되면 복사)."""
    fonts = profile_dir / "user" / "fonts"
    fonts.mkdir(parents=True, exist_ok=True)
    for f in files:
        dst = fonts / f.name
        if dst.exists():
            continue
        try:
            dst.symlink_to(f)
        except OSError:                                # Windows 는 링크 권한이 없을 수 있음
            import shutil
            shutil.copy2(f, dst)
