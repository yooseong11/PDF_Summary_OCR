#!/usr/bin/env python3
"""rhwp 개발용 CLI (Docker 없이 네이티브 실행, OS 자동 감지).

사용 (backend/ 에서):
  uv run python scripts/hwp_cli.py fetch                     # 이 OS용 릴리스 바이너리를 backend/bin 에 받음
  uv run python scripts/hwp_cli.py fetch --os windows --arch AMD64   # 다른 OS용 지정 (기본: 자동 감지)
  uv run python scripts/hwp_cli.py check                     # OS·바이너리·버전·capabilities 확인
  uv run python scripts/hwp_cli.py convert in.hwp [-o out.pdf]  # 변환 + 매니페스트 출력

OS별 차이(에셋명·압축·설치)는 scripts/hwp_os.py 에 분리돼 있고, 이 파일은 흐름만 담당한다.
표준 라이브러리만 사용한다.
"""
from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from urllib.request import urlopen

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from scripts import hwp_os  # noqa: E402
from app.errors import ExtractFailed  # noqa: E402
from app.services.extract.inputs import hwp  # noqa: E402

DEFAULT_VERSION = "v0.9.1"
RELEASE_BASE = "https://github.com/edwardkim/rhwp/releases/download"
BIN_DIR = BACKEND_DIR / "bin"


def _download(url: str, dest: Path) -> str:
    """URL 을 dest 에 저장하면서 sha256 반환."""
    h = hashlib.sha256()
    with urlopen(url, timeout=120) as r, open(dest, "wb") as f:
        while chunk := r.read(1 << 20):
            h.update(chunk)
            f.write(chunk)
    return h.hexdigest()


def cmd_fetch(args) -> int:
    try:
        profile = hwp_os.detect(args.os, args.arch)
    except hwp_os.UnsupportedOs as e:
        print(f"{e}", file=sys.stderr)
        return 1
    auto = "(자동 감지)" if not args.os and not args.arch else "(지정)"
    target = BIN_DIR / profile.binary
    if target.exists() and not args.force:
        print(f"이미 있음: {target} (--force 로 다시 받기)")
        return 0
    name = profile.asset(args.version)
    with tempfile.TemporaryDirectory(prefix="rhwp_fetch_") as td:
        td = Path(td)
        print(f"다운로드: {name} {auto}")
        digest = _download(f"{RELEASE_BASE}/{args.version}/{name}", td / name)
        sums = td / "SHA256SUMS.txt"
        _download(f"{RELEASE_BASE}/{args.version}/SHA256SUMS.txt", sums)
        want = next((ln.split()[0] for ln in sums.read_text().splitlines() if name in ln), None)
        if want is None:
            print(f"SHA256SUMS.txt 에 {name} 항목 없음", file=sys.stderr)
            return 1
        if digest != want:
            print(f"sha256 불일치: {digest} != {want}", file=sys.stderr)
            return 1
        print("sha256 확인됨")
        try:
            installed = profile.install(td / name, BIN_DIR)
        except (ValueError, tarfile.TarError, zipfile.BadZipFile) as e:
            print(f"설치 실패: {e}", file=sys.stderr)
            return 1
    print(f"설치됨: {installed} [{profile.os_name}/{profile.arch}]")
    return 0


def cmd_check(args) -> int:
    try:
        profile = hwp_os.detect()
        print(f"os: {profile.os_name}/{profile.arch} (자동 감지, 에셋 {profile.asset(DEFAULT_VERSION)})")
    except hwp_os.UnsupportedOs as e:
        print(f"os: {e}", file=sys.stderr)
        return 1
    cfg = {"hwp": {"bin": args.bin} if args.bin else {}}
    ok, where = hwp.available(cfg)
    if not ok:
        print(f"rhwp 없음: {where}", file=sys.stderr)
        print("'fetch' 명령으로 바이너리를 받으세요.", file=sys.stderr)
        return 1
    print(f"rhwp: {where}")
    r = subprocess.run([where, "--version"], capture_output=True, text=True, timeout=30)
    print(f"version: {(r.stdout or r.stderr).strip() or '(출력 없음)'} rc={r.returncode}")
    r = subprocess.run([where, "capabilities"], capture_output=True, text=True, timeout=30)
    out = (r.stdout or r.stderr).strip()
    print(f"capabilities: rc={r.returncode}\n{out[:3000]}")
    return 0 if r.returncode == 0 else 1


def cmd_convert(args) -> int:
    src = Path(args.input)
    if not src.exists():
        print(f"입력 없음: {src}", file=sys.stderr)
        return 1
    cfg = {"hwp": {"bin": args.bin or "", "profile": args.profile, "backend": args.backend,
                   "timeout_s": args.timeout}}
    try:
        pdf, manifest = hwp.to_pdf(src.read_bytes(), src.suffix, cfg)
    except ExtractFailed as e:
        print(f"변환 실패: {e}", file=sys.stderr)
        return 1
    out = Path(args.output) if args.output else src.with_suffix(".pdf")
    out.write_bytes(pdf)
    print(f"OK: {out} ({len(pdf)} bytes)")
    print(f"manifest: pageCount={manifest.get('pageCount')} rendered={manifest.get('renderedCount')}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="rhwp 개발용 CLI (fetch/check/convert, OS 자동 감지)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("fetch", help="이 OS용 릴리스 바이너리 다운로드")
    p.add_argument("--version", default=DEFAULT_VERSION, help=f"릴리스 태그 (기본 {DEFAULT_VERSION})")
    p.add_argument("--force", action="store_true", help="이미 있어도 다시 받기")
    p.add_argument("--os", default=None, help="OS 지정 (macos|linux|windows, 기본: 자동 감지)")
    p.add_argument("--arch", default=None, help="아키텍처 지정 (arm64|x86_64|aarch64|AMD64, 기본: 이 기기)")
    p = sub.add_parser("check", help="OS·바이너리·버전·capabilities 확인")
    p.add_argument("--bin", default="", help="rhwp 경로 직접 지정")
    p = sub.add_parser("convert", help="HWP/HWPX → PDF 변환")
    p.add_argument("input", help="입력 .hwp/.hwpx")
    p.add_argument("-o", "--output", default="", help="출력 PDF (기본: 입력과 같은 이름)")
    p.add_argument("--bin", default="", help="rhwp 경로 직접 지정")
    p.add_argument("--profile", default="print", help="출력 프로필 (기본 print)")
    p.add_argument("--backend", default="svg", help="PDF 백엔드 (기본 svg)")
    p.add_argument("--timeout", type=float, default=180, help="제한 초 (기본 180)")
    args = ap.parse_args()
    return {"fetch": cmd_fetch, "check": cmd_check, "convert": cmd_convert}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
