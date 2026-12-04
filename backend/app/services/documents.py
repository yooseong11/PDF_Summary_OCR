"""문서 파일 정책: 업로드 저장·삭제·미리보기 PDF, 업로드 작업 상태 전이.

라우터(routers/documents.py)는 요청을 받아 이 함수들을 부르고 응답만 만든다.
업로드 폴더(data_dir/uploads) 규칙은 여기 한 곳에서 계산해 저장과 삭제가 같은 곳을 본다.
"""
from __future__ import annotations

import logging
import json
import re
import uuid

import psycopg
from psycopg_pool import PoolTimeout
from collections.abc import Callable
from pathlib import Path

from .. import config, db
from ..errors import AppError, InternalError, NotFound
from . import execution, extract
from .extract.inputs import hwp, office
from . import jobs as jobstore
from .ai import AIService

log = logging.getLogger("pdfbrief.documents")


def upload_dir(cfg: dict) -> Path:
    """업로드 원본·변환 PDF 를 두는 폴더 (data_dir/uploads)."""
    return config.resolve(config.settings(cfg).storage.data_dir) / "uploads"


# ------------------------------------------------------------------ 저장
def store_upload(cfg: dict, data: bytes, name: str, kind: str, ex: extract.Extracted, image_ocr) -> dict:
    """추출 결과를 저장하고 IF-01 응답 내용을 돌려준다 (일반·스트리밍 공용).
    파일 저장이나 DB 기록이 실패하면 쓰다 만 파일을 지우고 예외를 그대로 올린다.
    반환: {document_id, file_name, page_count, ocr_used, ocr_pages, extract_s}"""
    pages, ocr_model, took, converted = ex
    up_dir = upload_dir(cfg)
    up_dir.mkdir(parents=True, exist_ok=True)
    stored = up_dir / f"{uuid.uuid4().hex}{Path(name).suffix.lower()}"
    paths = [stored]
    if converted is not None:
        paths.append(extract.preview_path(stored, kind))
    marker = stored.with_name(stored.stem + ".pending.json")
    marker.write_text(json.dumps([path.name for path in paths]), encoding="utf-8")
    try:
        stored.write_bytes(data)                              # 원본은 항상 그대로 보관
        if converted is not None:                            # HWP·Office 미리보기 PDF
            paths[1].write_bytes(converted)
        doc_id = db.create_document(name, stored, len(data), kind, pages, ocr_model, round(took, 2))
    except (psycopg.OperationalError, db.DBUnavailable, PoolTimeout):
        # COMMIT 직후 연결이 끊겼을 수 있다. 재시작 때 DB와 대조하기 전에는 지우지 않는다.
        raise
    except Exception:
        for path in paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                log.exception("failed to clean up upload file %s", path)
        try:
            marker.unlink(missing_ok=True)
        except OSError:
            log.exception("failed to clean up upload marker %s", marker)
        raise
    try:
        marker.unlink(missing_ok=True)
    except OSError:
        log.warning("업로드 완료 기록 정리는 다음 시작 때 재시도합니다: %s", marker)
    ocr_pages = [p["page_no"] for p in pages if p["source"] == "ocr" or p.get("ocr_regions")]
    log.info("upload document=%s file=%r pages=%d ocr_pages=%s image_ocr=%s extract=%.2fs",
             doc_id, name, len(pages), ocr_pages, image_ocr, took)
    return {"document_id": doc_id, "file_name": name, "page_count": len(pages), "ocr_used": bool(ocr_pages),
            "ocr_pages": ocr_pages, "extract_s": round(took, 2)}


# ------------------------------------------------------------------ 업로드 작업 (알약)
def record_extract(job_id: str, ev) -> None:
    """추출 진행 1건을 작업 레지스트리에 기록한다 (알약용)."""
    try:
        if isinstance(ev, dict):
            jobstore.update_progress(job_id, {"stage": "extracting", "step": ev.get("step"),
                                              "page": ev.get("page"), "pages": ev.get("pages")})
    except Exception as e:                      # 진행 기록 실패가 추출을 막지 않게 — 대신 로그는 남긴다
        log.warning("extract progress record failed job=%s: %s", job_id, e)


def track_extract(job_id: str | None, on_progress):
    """추출 진행 알림을 작업 레지스트리에도 기록하고 원래 곳으로 전달한다."""
    if job_id is None or on_progress is None:
        return on_progress

    def _wrapped(ev):
        record_extract(job_id, ev)
        return on_progress(ev)
    return _wrapped


def run_upload(job_id: str, cfg: dict, data: bytes, name: str, kind: str, ai: AIService, image_ocr,
               progress: Callable[[dict], None] | None = None) -> dict:
    """추출 → 저장. 진행은 작업 레지스트리(알약)에 기록하고, progress 가 있으면(스트리밍) 화면에도 보낸다.
    끝나면 작업에 문서를 연결하고, 실패하면 작업을 실패로 표시한다 (다음 업로드의 추출 차례가 풀리도록).
    예외는 그대로 올린다 — 공용 오류 핸들러(스트리밍이면 라우터의 스트림 처리)가 응답을 만든다."""
    on_progress = track_extract(job_id, progress) if progress else (lambda ev: record_extract(job_id, ev))
    try:
        extracted = execution.compute("extract", cfg, ai, (data, kind, image_ocr), on_progress)
        execution.check()
        res = store_upload(cfg, data, name, kind, extracted, image_ocr)
    except AppError as e:
        jobstore.fail_job(job_id, e.payload()["error"])
        raise
    except Exception as e:
        jobstore.fail_job(job_id, InternalError(str(e)).payload()["error"])
        raise
    jobstore.link_document(job_id, res["document_id"], res["file_name"])
    return res


# ------------------------------------------------------------------ 파일 조회·삭제
def original_file(doc: dict) -> Path:
    """업로드한 원본 파일 경로. 없으면 NotFound."""
    path = Path(doc["stored_path"])
    if not path.exists():
        raise NotFound("원본 파일이 없음")
    return path


def ensure_preview_pdf(doc: dict, cfg: dict) -> Path:
    """HWP·Office 의 미리보기 PDF(원본 옆 사이드카). 없으면(예: 수동 삭제) 원본을 지금 변환해 저장한다."""
    path = Path(doc["stored_path"])
    pdf = extract.preview_path(path, doc["file_type"])
    if not pdf.exists():
        if not path.exists():
            raise NotFound("원본 파일이 없음")
        conv = hwp.to_pdf if doc["file_type"] == "hwp" else office.to_pdf
        pdf.write_bytes(conv(path.read_bytes(), path.suffix, cfg)[0])
    return pdf


def remove_files(cfg: dict, doc: dict) -> None:
    """업로드 폴더 안의 원본과 변환 PDF 사이드카만 지운다 (DB 경로가 폴더 밖을 가리키면 손대지 않음). 실패해도 삭제는 성공으로."""
    up_dir = upload_dir(cfg).resolve()
    stored = Path(doc["stored_path"])
    targets = {stored, extract.preview_path(stored, doc["file_type"])}
    for f in targets:
        try:
            f = f.resolve()
            if f.parent != up_dir:
                log.warning("delete: 업로드 폴더 밖 파일은 지우지 않음 %s", f)
                continue
            f.unlink(missing_ok=True)
        except OSError as e:
            log.warning("delete: 파일 삭제 실패 %s (%s)", f, e)


def recover_upload_files(cfg: dict) -> None:
    """미완료 기록이 있는 파일만 정리한다. 기존 사용자 파일은 추측해서 지우지 않는다."""
    folder = upload_dir(cfg)
    if not folder.exists():
        return
    stored_paths = {str(Path(p).resolve()) for p in db.upload_paths()}
    for marker in folder.glob("*.pending.json"):
        if not re.fullmatch(r"[0-9a-f]{32}\.pending\.json", marker.name):
            continue
        try:
            names = json.loads(marker.read_text(encoding="utf-8"))
            stem = marker.name[:32]
            if (not isinstance(names, list) or not names or
                    any(not isinstance(n, str) or Path(n).name != n or Path(n).stem != stem for n in names)):
                log.warning("잘못된 업로드 복구 기록: %s", marker)
                continue
            paths = [folder / name for name in names]
            if not any(str(path.resolve()) in stored_paths for path in paths):
                for path in paths:
                    path.unlink(missing_ok=True)
            marker.unlink(missing_ok=True)
        except (OSError, ValueError):
            log.exception("업로드 복구 실패: %s", marker)


def delete_result(doc_id: int, mode: str | None, cfg: dict) -> dict | None:
    with jobstore.document_mutation():
        jobstore.ensure_document_idle(doc_id)
        try:
            doc = db.delete_result(doc_id, mode)
        except KeyError as exc:
            raise NotFound(str(exc)) from exc
        if doc is not None:
            remove_files(cfg, doc)
        return doc
