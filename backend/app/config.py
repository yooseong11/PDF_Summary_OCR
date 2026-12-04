"""설정 로딩: backend/config.yaml + .env (NFR-05, NFR-10).

- config.get() 은 config.yaml 을 읽은 dict (함수들이 cfg: dict 로 받아 쓴다). 값을 읽을 때는 기본값을 코드에 적지 말고
  config.settings(cfg) 의 타입 있는 뷰를 쓴다 (기본값은 settings.py 한 곳).
- 앱이 읽는 환경변수 이름은 이 파일에 모은다. OS 가 정하는 값(WINDIR·LOCALAPPDATA·ProgramFiles)은 그 경로를 찾는 코드에 둔다.
"""
from __future__ import annotations

import copy
import os
from pathlib import Path

import yaml
from dotenv import load_dotenv

from .settings import Settings

# ---------------------------------------------------------------- 환경변수 (앱이 정한 이름)
ENV_CONFIG = "PDFBRIEF_CONFIG"                 # 다른 config.yaml 경로
ENV_FAKE_AI = "PDFBRIEF_FAKE_AI"               # 1 이면 ai.mode 를 fake 로 (설정 파일보다 우선)
ENV_DATABASE_URL = "DATABASE_URL"              # .env — 설정의 database.url 이 있으면 그쪽이 우선 (테스트)
ENV_OFFICE_BIN = "OFFICE_BIN"                  # soffice 경로 (설정 office.bin 다음)
ENV_OFFICE_SYSTEM_BIN = ("LIBREOFFICE_BIN", "SOFFICE_BIN")   # soffice 경로 — 시스템 탐색에서 가장 먼저 봄
ENV_RHWP_BIN = "RHWP_BIN"                      # rhwp 경로 (설정 hwp.bin 다음)
ENV_HTTPS_ENABLED, ENV_SSL_CERTFILE, ENV_SSL_KEYFILE = "HTTPS_ENABLED", "SSL_CERTFILE", "SSL_KEYFILE"
TLS_ACTIVE_ENV = "PDFBRIEF_TLS_ACTIVE"         # python -m app 이 TLS 로 띄웠다는 표시 (uvicorn 직접 실행과 구분)

BACKEND_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = Path(os.environ.get(ENV_CONFIG, BACKEND_DIR / "config.yaml"))

load_dotenv(BACKEND_DIR / ".env")

_active: dict | None = None
_parsed: tuple[dict, Settings] | None = None    # (검증한 dict, 그 결과) — 활성 설정은 한 번만 검증한다


def office_bin_env() -> str | None:
    return os.environ.get(ENV_OFFICE_BIN) or None


def office_system_bin_env() -> str | None:
    return next((os.environ[n] for n in ENV_OFFICE_SYSTEM_BIN if os.environ.get(n)), None)


def rhwp_bin_env() -> str | None:
    return os.environ.get(ENV_RHWP_BIN) or None


def tls_launched() -> bool:
    """python -m app 이 TLS 로 서버를 띄웠는지 (check_tls 가 uvicorn 직접 실행과 구분하는 데 씀)."""
    return os.environ.get(TLS_ACTIVE_ENV) == "1"


def mark_tls_launched() -> None:
    os.environ[TLS_ACTIVE_ENV] = "1"


# ---------------------------------------------------------------- 설정 dict
def resolve(p: str | Path) -> Path:
    """설정의 상대 경로는 backend/ 기준."""
    p = Path(p).expanduser()
    return p if p.is_absolute() else (BACKEND_DIR / p).resolve()


def load() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    if os.environ.get(ENV_FAKE_AI) == "1":
        cfg.setdefault("ai", {})["mode"] = "fake"
    return cfg


def get() -> dict:
    global _active
    if _active is None:
        _active = load()
    return _active


def set_active(cfg: dict) -> None:
    """테스트 등에서 설정 전체를 교체."""
    global _active
    _active = cfg


def settings(cfg: dict | None = None) -> Settings:
    """cfg(없으면 현재 설정)의 타입 있는 뷰. 없는 값은 settings.py 의 기본값. 값이 잘못됐으면 ValidationError.
    활성 설정(config.get())은 처음 한 번만 검증하고 같은 결과를 돌려준다 — 활성 dict 는 바꾸지 말 것 (바꾸면 set_active 로 교체).
    그 밖의 dict(테스트가 넘기는 일부 항목만 있는 dict 등)는 부를 때마다 검증한다."""
    global _parsed
    if cfg is None:
        cfg = get()
    if cfg is not _active:
        return Settings.model_validate(cfg)
    cached = _parsed
    if cached is None or cached[0] is not cfg:
        cached = _parsed = (cfg, Settings.model_validate(cfg))
    return cached[1]


def with_patch(patch: dict) -> dict:
    """설정 파일 원본에 patch 를 깊게 병합한 사본 (이전에 바꾼 설정이 섞이지 않게 원본 기준)."""
    base = copy.deepcopy(load())

    def merge(a: dict, b: dict):
        for k, v in b.items():
            if isinstance(v, dict) and isinstance(a.get(k), dict):
                merge(a[k], v)
            else:
                a[k] = v
    merge(base, patch)
    return base


def database_url(cfg: dict | None = None) -> str:
    """접속 정보는 .env 의 DATABASE_URL (NFR-05). 테스트는 설정의 database.url 로 덮어쓴다."""
    url = settings(cfg).database.url or os.environ.get(ENV_DATABASE_URL)
    if not url:
        raise RuntimeError("DATABASE_URL 이 없습니다. backend/.env 에 DATABASE_URL=postgresql://... 를 적으세요 (README 참고)")
    return url


class TLS:
    """HTTPS 설정 (기본 끔). 환경변수가 있으면 설정 파일(server.https/certfile/keyfile)보다 우선 —
    HTTPS_ENABLED (1 이면 켬, 0 이면 끔, 비어 있으면 설정 파일 값), SSL_CERTFILE, SSL_KEYFILE (ai.mode 의 PDFBRIEF_FAKE_AI 와 같은 방식)."""

    def __init__(self, enabled: bool, certfile: Path | None, keyfile: Path | None):
        self.enabled, self.certfile, self.keyfile = enabled, certfile, keyfile

    def problem(self) -> str | None:
        """켜져 있는데 인증서·개인키가 없으면 그 이유 (None 이면 문제없음 또는 꺼짐)."""
        if not self.enabled:
            return None
        for label, env, path in (("인증서(PEM)", ENV_SSL_CERTFILE, self.certfile), ("개인키(PEM)", ENV_SSL_KEYFILE, self.keyfile)):
            if path is None:
                return f"HTTPS 가 켜져 있지만 {label} 경로가 없습니다 ({env} 또는 config.yaml server.{env[4:].lower()})"
            if not path.is_file():
                return f"HTTPS {label} 파일이 없습니다: {path} ({env})"
        return None


def tls(cfg: dict | None = None) -> TLS:
    srv = settings(cfg).server
    env = os.environ.get(ENV_HTTPS_ENABLED, "").strip()
    enabled = env == "1" if env else srv.https

    def path(env_name: str, configured: str) -> Path | None:
        v = os.environ.get(env_name, "").strip() or (configured or "").strip()
        return resolve(v) if v else None
    return TLS(enabled, path(ENV_SSL_CERTFILE, srv.certfile), path(ENV_SSL_KEYFILE, srv.keyfile))
