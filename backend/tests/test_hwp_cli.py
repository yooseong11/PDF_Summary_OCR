"""scripts/hwp_cli.py OS 분리 계층(hwp_os) 테스트. 네트워크·DB 없이 돈다."""
from __future__ import annotations

import stat
import tarfile
import zipfile

import pytest

from scripts.hwp_os import UnsupportedOs, detect

# 릴리스 워크플로(release-binary.yml) 규격 그대로
CASES = [
    ("Darwin", "arm64", "macos", "rhwp", "rhwp-v0.9.1-macos-aarch64.tar.gz"),
    ("Darwin", "x86_64", "macos", "rhwp", "rhwp-v0.9.1-macos-x86_64.tar.gz"),
    ("Linux", "x86_64", "linux", "rhwp", "rhwp-v0.9.1-linux-x86_64.tar.gz"),
    ("Linux", "aarch64", "linux", "rhwp", "rhwp-v0.9.1-linux-aarch64.tar.gz"),
    ("Windows", "AMD64", "windows", "rhwp.exe", "rhwp-v0.9.1-windows-x86_64.zip"),
]


@pytest.mark.parametrize("system,machine,os_name,binary,asset", CASES)
def test_asset_names(system, machine, os_name, binary, asset):
    p = detect(system, machine)
    assert (p.os_name, p.binary, p.asset("v0.9.1")) == (os_name, binary, asset)


@pytest.mark.parametrize("system,machine", [("macos", "arm64"), ("windows", "AMD64"), ("linux", "x86_64")])
def test_detect_accepts_short_os_names(system, machine):
    assert detect(system, machine).asset("v0.9.1").startswith("rhwp-v0.9.1-")


@pytest.mark.parametrize("system,machine", [("Windows", "ARM64"), ("FreeBSD", "x86_64"),
                                            ("Linux", "riscv64"), ("Darwin", "ppc")])
def test_unsupported_os_or_arch(system, machine):
    with pytest.raises(UnsupportedOs):
        detect(system, machine)


def test_detect_auto_this_machine():
    p = detect()
    assert p.asset("v0.9.1").startswith("rhwp-v0.9.1-") and p.binary.startswith("rhwp")


def _tar_with_member(path, member, content: bytes):
    import io
    with tarfile.open(path, "w:gz") as tf:
        info = tarfile.TarInfo(member)
        info.size = len(content)
        tf.addfile(info, io.BytesIO(content))


def test_install_tar_gz(tmp_path):
    arc = tmp_path / "a.tar.gz"
    _tar_with_member(arc, "rhwp/rhwp", b"fakebin")
    out = detect("Darwin", "arm64").install(arc, tmp_path / "bin")
    assert out.read_bytes() == b"fakebin" and out.stat().st_mode & stat.S_IXUSR


def test_install_zip(tmp_path):
    arc = tmp_path / "a.zip"
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("rhwp/rhwp.exe", b"fakebin")
    out = detect("Windows", "AMD64").install(arc, tmp_path / "bin")
    assert out.name == "rhwp.exe" and out.read_bytes() == b"fakebin"


def test_install_missing_member(tmp_path):
    arc = tmp_path / "a.tar.gz"
    _tar_with_member(arc, "rhwp/README.md", b"x")
    with pytest.raises(ValueError):
        detect("Linux", "x86_64").install(arc, tmp_path / "bin")
