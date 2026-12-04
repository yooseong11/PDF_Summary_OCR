"""LibreOffice 탐색(앱)·설치 도구(scripts/setup_office) — 실제 설치 없이 명령 선택·탐지만 검증."""
import subprocess

from app.services.extract.inputs import office as off
from scripts import setup_office as so


def test_find_soffice_prefers_env(monkeypatch, tmp_path):
    fake = tmp_path / "soffice"
    fake.write_text("x")
    monkeypatch.setenv("LIBREOFFICE_BIN", str(fake))
    assert off.find_soffice() == str(fake)


def test_find_soffice_none_when_missing(monkeypatch):
    monkeypatch.delenv("LIBREOFFICE_BIN", raising=False)
    monkeypatch.delenv("SOFFICE_BIN", raising=False)
    monkeypatch.setattr("shutil.which", lambda *a, **k: None)
    monkeypatch.setattr("app.services.extract.inputs.office.MAC_APP_BIN", "/nonexistent/soffice")
    monkeypatch.setattr(off, "_windows_candidates", lambda: [])
    assert off.find_soffice() is None


def test_find_soffice_windows_default_location(monkeypatch, tmp_path):
    """PATH 에 없어도 Windows 기본 설치 위치(Program Files\\LibreOffice\\program)에 있으면 찾는다."""
    exe = tmp_path / "LibreOffice" / "program" / "soffice.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("x")
    monkeypatch.delenv("LIBREOFFICE_BIN", raising=False)
    monkeypatch.delenv("SOFFICE_BIN", raising=False)
    monkeypatch.setattr("shutil.which", lambda *a, **k: None)
    monkeypatch.setattr("app.services.extract.inputs.office.MAC_APP_BIN", "/nonexistent/soffice")
    monkeypatch.setattr("platform.system", lambda: "Windows")
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "missing"))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path))
    assert off.find_soffice() == str(exe)


def test_windows_candidates_empty_on_other_os(monkeypatch):
    monkeypatch.setattr("platform.system", lambda: "Linux")
    assert off._windows_candidates() == []


def test_install_macos_uses_brew_cask(monkeypatch):
    monkeypatch.setattr("platform.system", lambda: "Darwin")
    monkeypatch.setattr("shutil.which", lambda n: "/opt/homebrew/bin/brew" if n == "brew" else None)
    calls = []
    monkeypatch.setattr("subprocess.run", lambda cmd, **k: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0))
    assert so.install()[0] is True
    assert calls == [["brew", "install", "--cask", "libreoffice"]]


def test_install_macos_no_brew_fails_with_reason(monkeypatch):
    monkeypatch.setattr("platform.system", lambda: "Darwin")
    monkeypatch.setattr("shutil.which", lambda *a, **k: None)
    ok, reason = so.install()
    assert ok is False and "Homebrew" in reason


def test_install_linux_apt_with_sudo(monkeypatch):
    monkeypatch.setattr("platform.system", lambda: "Linux")
    monkeypatch.setattr("shutil.which", lambda n: "/usr/bin/apt-get" if n == "apt-get" else None)
    monkeypatch.setattr("os.geteuid", lambda: 1000)
    calls = []
    monkeypatch.setattr("subprocess.run", lambda cmd, **k: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0))
    assert so.install()[0] is True
    assert calls[0][:3] == ["sudo", "-n", "apt-get"]


def test_install_never_raises(monkeypatch):
    monkeypatch.setattr("platform.system", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    assert so.install()[0] is False


def test_ensure_skips_install_when_present(monkeypatch):
    monkeypatch.setattr(so, "find_soffice", lambda: "/usr/bin/soffice")
    monkeypatch.setattr(so, "install", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not install")))
    assert so.ensure() == (True, "/usr/bin/soffice")
