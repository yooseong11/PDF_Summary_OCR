"""백엔드 실행: cd backend && uv run python -m app [--host 127.0.0.1] [--port 8000]

주소·포트는 config.yaml server 섹션 (인자로 덮어쓰기). HTTPS 는 기본 끔 —
HTTPS_ENABLED=1 + SSL_CERTFILE·SSL_KEYFILE (또는 config.yaml server.https/certfile/keyfile) 이면 TLS 로 띄운다.
인증서·개인키가 없으면 이유를 로그에 남기고 종료한다 (README '2. 실행 > HTTPS').
"""
from __future__ import annotations

import argparse
import logging
import os
import sys

import uvicorn

from . import config
from .main import check_tls, setup_logging


def main(argv: list[str] | None = None) -> int:
    cfg = config.get()
    srv = config.settings(cfg).server
    ap = argparse.ArgumentParser(prog="python -m app", description="Dr.Doc(똑똑) 백엔드")
    ap.add_argument("--host", default=srv.host)
    ap.add_argument("--port", type=int, default=srv.port)
    args = ap.parse_args(argv)

    setup_logging(cfg)
    t = config.tls(cfg)
    kw: dict = {}
    if t.enabled:
        config.mark_tls_launched()
        try:
            check_tls(cfg)                                     # 파일이 없으면 이유를 로그에 남기고 종료
        except RuntimeError:
            return 1
        kw = {"ssl_certfile": str(t.certfile), "ssl_keyfile": str(t.keyfile)}
    logging.getLogger("pdfbrief").info("listen %s://%s:%d", "https" if t.enabled else "http", args.host, args.port)
    uvicorn.run("app.main:app", host=args.host, port=args.port, **kw)
    return 0


if __name__ == "__main__":
    sys.exit(main())
