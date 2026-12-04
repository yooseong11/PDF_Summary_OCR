"""Dr.Doc(똑똑) 백엔드 진입점.

실행: cd backend && uv run python -m app            (config.yaml server 의 주소·포트, HTTPS 설정 반영)
      또는 uv run uvicorn app.main:app --port 8000  (http 전용 — 예전 방식, HTTPS_ENABLED=1 이면 시작을 거부)
      가짜 AI(모델 없이): PDFBRIEF_FAKE_AI=1 uv run python -m app
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from psycopg_pool import PoolTimeout
from pydantic import ValidationError

from . import config, db
from .errors import AppError, DBError, InternalError, InvalidRequest
from .routers import documents, jobs, search
from .services import ai as ai_service
from .services.extract.inputs import hwp as hwp_service
from .services.extract.inputs import office as office_service

log = logging.getLogger("pdfbrief")


def setup_logging(cfg: dict) -> None:
    """요청·오류·AI 호출 시간을 파일 로그로 (NFR-08)."""
    log_dir = config.resolve(config.settings(cfg).storage.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger("pdfbrief")
    if root.handlers:
        return
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = RotatingFileHandler(log_dir / "app.log", maxBytes=5 * 2**20, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    root.addHandler(fh)
    root.addHandler(sh)
    root.setLevel(logging.INFO)


TLS_ACTIVE_ENV = config.TLS_ACTIVE_ENV         # python -m app 이 TLS 로 띄웠다는 표시 (테스트가 여기서 가져다 씀)


def check_tls(cfg: dict) -> None:
    """HTTPS 가 켜져 있는데 인증서·개인키가 없거나, TLS 없이 실행됐으면 이유를 로그에 남기고 시작을 막는다.
    꺼져 있으면(기본) 아무것도 하지 않는다 — 예전과 똑같이 http."""
    t = config.tls(cfg)
    why = t.problem()
    if why is None and t.enabled and not config.tls_launched() and "--ssl-certfile" not in sys.argv:
        why = ("HTTPS 가 켜져 있지만 TLS 없이 실행되었습니다 — `uv run python -m app` 으로 실행하세요 "
               "(uvicorn 을 직접 쓰면 --ssl-certfile/--ssl-keyfile 필요)")
    if why:
        log.error("시작 중단: %s", why)
        raise RuntimeError(why)


def create_app(cfg: dict | None = None, ai: ai_service.AIService | None = None) -> FastAPI:
    if cfg is not None:
        config.set_active(cfg)
    cfg = config.get()
    try:
        config.settings(cfg)                           # 설정 값이 잘못됐으면(숫자 자리에 글자 등) 요청 중이 아니라 시작할 때 알린다
    except ValidationError as e:
        log.error("시작 중단: config.yaml 값이 올바르지 않습니다 — %s", "; ".join(
            f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()))
        raise
    setup_logging(cfg)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        check_tls(cfg)                                 # HTTPS 설정이 잘못됐으면 시작하지 않음 (DB 실패와 같은 방식)
        db.init(config.database_url(cfg))              # PostgreSQL 접속 + 스키마 적용 (실패하면 시작하지 않음)
        from .services.documents import recover_upload_files
        from .services import jobs as jobstore
        try:
            recover_upload_files(cfg)
            db.recover_pending_indexes()
            if office_service.available(cfg)[0]:
                log.info("LibreOffice: 사용 가능")
            else:
                log.warning("LibreOffice 없음 — Office 문서는 비활성화됩니다 (설치: cd backend && uv run python -m scripts.setup_office)")
            app.state.ai = ai or ai_service.create(cfg)
            jobstore.initialize(cfg, app.state.ai)
        except BaseException:
            try:
                if hasattr(app.state, "ai"):
                    app.state.ai.shutdown()
            finally:
                db.close()
            raise
        log.info("started ai_mode=%s db=postgresql", app.state.ai.mode)
        try:
            yield
        finally:
            await asyncio.to_thread(jobstore.shutdown)
            try:
                app.state.ai.shutdown()
            finally:
                db.close()

    app = FastAPI(title="Dr.Doc (똑똑)", version="0.1.0", lifespan=lifespan)
    app.state.cfg = cfg                                # 라우터는 deps.get_cfg 로 받는다 (config.get() 을 직접 읽지 않음)
    app.add_middleware(CORSMiddleware, allow_origins=config.settings(cfg).server.cors_origins,
                       allow_methods=["*"], allow_headers=["*"],
                       expose_headers=["Content-Disposition"])

    @app.middleware("http")
    async def access_log(request: Request, call_next):
        t0 = time.perf_counter()
        response = await call_next(request)
        if request.url.path.startswith("/api"):
            log.info("%s %s -> %s %.2fs", request.method, request.url.path, response.status_code, time.perf_counter() - t0)
        return response

    @app.exception_handler(AppError)
    async def app_error(request: Request, exc: AppError):
        level = logging.ERROR if exc.status >= 500 else logging.WARNING
        log.log(level, "%s %s: %s (%s)", request.url.path, exc.code, exc.detail, exc.msg_id)
        return JSONResponse(exc.payload(), status_code=exc.status)

    async def db_down(request: Request, exc: Exception):
        log.error("DB 연결 오류 %s: %s", request.url.path, exc)
        return JSONResponse(DBError(str(exc)[:300]).payload(), status_code=DBError.status)

    app.add_exception_handler(psycopg.OperationalError, db_down)   # DB 컨테이너가 꺼짐 등
    app.add_exception_handler(PoolTimeout, db_down)                # 연결 풀이 DB 에 닿지 못함
    app.add_exception_handler(db.DBUnavailable, db_down)           # 풀이 아직 없거나 첫 접속 실패 (예전엔 500 으로 나감)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        err = InvalidRequest(str(exc.errors()))
        return JSONResponse(err.payload(), status_code=err.status)

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        log.exception("unhandled error on %s", request.url.path)
        err = InternalError(str(exc))
        return JSONResponse(err.payload(), status_code=err.status)

    @app.get("/api/config", tags=["system"], summary="화면에서 쓰는 설정값과 모델 준비 상태")
    def client_config(request: Request):
        c = request.app.state.cfg
        s = config.settings(c)
        st = request.app.state.ai.status()
        return {
            "max_upload_mb": s.upload.max_mb,
            "allowed_exts": s.upload.allowed_exts or [],
            "ai_timeout_s": s.ai.timeout_s,
            "page_size": s.search.page_size,
            "max_pages": s.extract.max_pages,
            "image_ocr_default": s.extract.image_ocr.enabled,
            "hwp": dict(zip(("available", "detail"), hwp_service.available(c))),   # HWP 변환기(rhwp) 준비 여부
            "office": dict(zip(("available", "detail"), office_service.available(c))),   # Office 변환기(soffice) 준비 여부
            "ai": st,
        }

    @app.get("/api/health", tags=["system"])
    def health():
        return {"status": "ok"}

    app.include_router(documents.router)
    app.include_router(jobs.router)
    app.include_router(search.router)
    return app


app = create_app()
