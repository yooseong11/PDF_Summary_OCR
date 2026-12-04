"""HWP/HWPX → PDF 변환 (rhwp 네이티브 바이너리 호출).

- 변환 결과가 PDF 바이트이므로 이후 처리는 기존 PDF 추출 경로를 그대로 쓴다.
- 바이너리 탐색 순서: 설정 hwp.bin → 환경변수 RHWP_BIN → backend/bin/rhwp → PATH 의 rhwp.
  (외부 실행 파일 경로를 설정·환경변수로 바꾸는 패턴 — llama-server 의 server_bin/LLAMA_SERVER 와 동일)
- macOS ARM 개발 기준. 폰트는 시스템 폰트 기본, hwp.font_paths + RHWP_FONT_PATH 로 추가.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .... import config
from ....errors import ExtractFailed

log = logging.getLogger("pdfbrief.hwp")

BIN_NAME = "rhwp"


def _exe() -> str:
    return BIN_NAME + (".exe" if os.name == "nt" else "")


def find_bin(cfg: dict) -> str:
    """쓸 수 있는 rhwp 실행 파일 경로. 없으면 ExtractFailed."""
    hwp = config.settings(cfg).hwp
    cands = []
    if hwp.bin:
        cands.append(str(config.resolve(hwp.bin)))
    if config.rhwp_bin_env():
        cands.append(config.rhwp_bin_env())
    cands.append(str(config.BACKEND_DIR / "bin" / _exe()))
    for c in cands:
        if c and Path(c).is_file() and os.access(c, os.X_OK):
            return c
    found = shutil.which(_exe())
    if found:
        return found
    raise ExtractFailed(f"HWP 변환기(rhwp)를 찾을 수 없음 (확인: {', '.join(cands)}, PATH)")


def available(cfg: dict) -> tuple[bool, str]:
    """(사용 가능 여부, 바이너리 경로 또는 사유)."""
    try:
        return True, find_bin(cfg)
    except ExtractFailed as e:
        return False, str(e)


def to_pdf(data: bytes, suffix: str, cfg: dict) -> tuple[bytes, dict]:
    """HWP/HWPX 바이트 → (PDF 바이트, rhwp --json 매니페스트). 실패하면 ExtractFailed."""
    hwp = config.settings(cfg).hwp
    timeout = float(hwp.timeout_s)
    profile = hwp.profile                           # 인쇄 등가 (편집용 placeholder 억제)
    backend = hwp.backend                           # direct 는 native-skia 빌드 필요
    exe = find_bin(cfg)
    suffix = suffix.lower() if suffix.lower() in (".hwp", ".hwpx") else ".hwp"
    with tempfile.TemporaryDirectory(prefix="hwp2pdf_") as td:
        src = Path(td) / f"input{suffix}"
        out = Path(td) / "output.pdf"
        src.write_bytes(data)
        cmd = [exe, "export-pdf", str(src), "-o", str(out), "--json",
               "--profile", profile, "--backend", backend]
        for fp in hwp.font_paths:
            cmd += ["--font-path", str(config.resolve(fp))]
        log.info("hwp convert profile=%s backend=%s bytes=%d timeout=%.0fs", profile, backend,
                 len(data), timeout)
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=timeout, env=dict(os.environ))
        except subprocess.TimeoutExpired as e:
            raise ExtractFailed(f"HWP 변환 제한 시간({timeout:.0f}s) 초과") from e
        stdout = p.stdout.decode("utf-8", "replace")
        stderr = p.stderr.decode("utf-8", "replace")
        if p.returncode != 0 or not out.exists():
            log.warning("hwp convert failed rc=%s stderr=%s", p.returncode, stderr[-2000:])
            raise ExtractFailed(f"HWP 변환 실패: {(stderr.strip() or stdout.strip())[-500:] or '원인 불명'}")
        pdf = out.read_bytes()
        if not pdf.startswith(b"%PDF-"):
            raise ExtractFailed("HWP 변환 결과가 PDF 가 아님")
        try:
            manifest = json.loads(stdout) if stdout.strip() else {}
        except json.JSONDecodeError:
            log.warning("hwp manifest not JSON: %s", stdout[:300])
            manifest = {}
        log.info("hwp convert ok pdf_bytes=%d manifest=%s", len(pdf), manifest)
        return pdf, manifest
