"""OS별 rhwp 바이너리 규격 (hwp_cli.py 의 OS 분리 계층).

- detect(): 현재 OS·아키텍처 자동 감지 → OS별 지원 객체. 인자로 지정도 가능.
- OS별 차이는 각 클래스 안에만 있다: 릴리스 에셋명 + 압축 해제·설치 절차.
- 순수 로직(네트워크 없음)이라 단위 테스트가 직접 검증한다 (tests/test_hwp_cli.py).
"""
from __future__ import annotations

import os
import platform
import shutil
import tarfile
import zipfile
from pathlib import Path


class UnsupportedOs(Exception):
    """릴리스 바이너리가 없는 OS·아키텍처."""


class OsSupport:
    """기본 = tar.gz 규격 (macOS·Linux). Windows 는 아래에서 덮어쓴다."""

    os_name = ""
    binary = "rhwp"
    ext = "tar.gz"
    arches: dict[str, str] = {}        # platform.machine() 값 → 릴리스 arch

    def __init__(self, machine: str):
        arch = self.arches.get(machine)
        if arch is None:
            raise UnsupportedOs(f"미지원 아키텍처: {self.os_name} {machine} "
                                f"(가능: {', '.join(sorted(self.arches)) or '없음'})")
        self.machine = machine
        self.arch = arch

    def asset(self, version: str) -> str:
        """릴리스 에셋 파일명. 예) rhwp-v0.9.1-macos-aarch64.tar.gz"""
        return f"rhwp-{version}-{self.os_name}-{self.arch}.{self.ext}"

    def install(self, archive: Path, dest_dir: Path) -> Path:
        """압축에서 바이너리만 꺼내 dest_dir 에 설치하고 경로 반환."""
        member = f"rhwp/{self.binary}"          # 릴리스 포장 규격: rhwp/ 폴더 안에 바이너리
        dest_dir.mkdir(parents=True, exist_ok=True)
        try:
            with tarfile.open(archive) as tf:
                src = tf.extractfile(member)
                if src is None:
                    raise ValueError(f"{archive} 안에 {member} 없음 (릴리스 규격 변경?)")
                target = dest_dir / self.binary
                with open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
        except (tarfile.TarError, KeyError, OSError) as e:
            raise ValueError(f"{archive} 설치 실패: {e}") from e
        target.chmod(0o755)
        return target


class MacOS(OsSupport):
    os_name = "macos"
    arches = {"arm64": "aarch64", "x86_64": "x86_64"}


class Linux(OsSupport):
    os_name = "linux"
    arches = {"aarch64": "aarch64", "x86_64": "x86_64"}


class Windows(OsSupport):
    os_name = "windows"
    binary = "rhwp.exe"
    ext = "zip"
    arches = {"AMD64": "x86_64"}      # 릴리스는 x86_64 만 (ARM64 Windows 미지원)

    def install(self, archive: Path, dest_dir: Path) -> Path:
        member = f"rhwp/{self.binary}"
        dest_dir.mkdir(parents=True, exist_ok=True)
        try:
            with zipfile.ZipFile(archive) as zf:
                target = dest_dir / self.binary
                target.write_bytes(zf.read(member))
        except (zipfile.BadZipFile, KeyError, OSError) as e:
            raise ValueError(f"{archive} 설치 실패: {e}") from e
        return target                   # Windows 는 실행 비트 불필요


_SYSTEMS = {"darwin": MacOS, "macos": MacOS, "linux": Linux, "windows": Windows, "win32": Windows}


def detect(system: str | None = None, machine: str | None = None) -> OsSupport:
    """OS 자동 감지 (인자 생략 시 이 기기). system 은 'Darwin'·'macos' 둘 다 받는다."""
    system = system or platform.system()
    cls = _SYSTEMS.get(system.lower())
    if cls is None:
        raise UnsupportedOs(f"미지원 OS: {system} (가능: macos, linux, windows)")
    return cls(machine or platform.machine())


def current_asset(version: str) -> str:
    """이 기기용 에셋 파일명 (로그·안내용)."""
    return detect().asset(version)


if __name__ == "__main__":
    p = detect()
    print(f"os={p.os_name} arch={p.arch} machine={p.machine} binary={p.binary}")
    print(f"asset={p.asset('v0.9.1')}")
    print(f"cpu_count={os.cpu_count()}")
