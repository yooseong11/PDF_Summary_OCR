"""문서 API: IF-01 업로드·추출, IF-02 요약, IF-03 목록·검색, IF-04 상세, IF-05 다운로드, 요약 결과 삭제 (v0.22)."""
from __future__ import annotations

import json
import logging
import mimetypes
import queue
import threading
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse

from .. import config, db
from ..errors import AppError, InternalError, NotFound, SummaryNotReady
from ..schemas import (DeleteResponse, DocumentDetail, ListItem, ListResponse, SummaryMode, SummaryRequest,
                       SummaryResponse, UploadResponse)
from ..services import documents as docs
from ..services import export, extract, pipeline, search
from ..services import jobs as jobstore
from ..services.ai import normalize_llm

router = APIRouter(prefix="/api/documents", tags=["documents"])
log = logging.getLogger("pdfbrief.api")


def _ai(request: Request):
    return request.app.state.ai


def _doc_or_404(doc_id: int) -> dict:
    d = db.get_document(doc_id)
    if not d:
        raise NotFound(f"document {doc_id}")
    return d


# ------------------------------------------------------------------ IF-01
def _stream_events(what: str, work):
    """진행 NDJSON 줄 생성기: {"page", "pages", "step"} … 마지막 줄 {"done": true, "result" | "error"}.
    work(on_progress) 는 별도 스레드에서 돌리고 (결과 모델을 돌려줌), 진행 알림을 큐로 받아 한 줄씩 내보낸다."""
    q: queue.Queue = queue.Queue()

    def worker():
        try:
            q.put({"done": True, "result": work(q.put).model_dump()})
        except AppError as e:
            log.warning("%s: %s %s (%s)", what, e.code, e.detail, e.msg_id)
            q.put({"done": True, "error": e.payload()["error"]})
        except Exception as e:                                # 처리 못 한 오류도 스트림 형식으로
            log.exception("streamed %s failed", what)
            q.put({"done": True, "error": InternalError(str(e)).payload()["error"]})

    threading.Thread(target=worker, daemon=True).start()
    while True:
        ev = q.get()
        yield json.dumps(ev, ensure_ascii=False) + "\n"
        if ev.get("done"):
            break


@router.post("", response_model=UploadResponse, summary="IF-01 업로드 및 텍스트·OCR 추출")
def upload(request: Request, file: UploadFile = File(...),
           image_ocr: bool | None = Form(None, description="글자가 있는 쪽의 그림(그래프·캡처)도 읽기. 생략하면 설정 기본값(켬) — false 로 문서마다 끌 수 있음"),
           stream: bool = Query(False, description="1 이면 진행 상황을 NDJSON 줄로 보내고 마지막 줄에 결과 (화면 진행 막대용)")):
    cfg = config.get()
    data = file.file.read()
    name = Path(file.filename or "upload").name
    kind = extract.validate(data, name, cfg)                  # 형식·크기 오류는 스트리밍 전에 일반 오류 응답으로
    tracked = jobstore.create_upload_job(name, _ai(request))  # 알약용: 서버 등록은 요청 도착 즉시
    tracked_id = tracked["job_id"]
    jobstore.wait_extract_turn(tracked_id)                     # 추출은 한 번에 하나씩 (FIFO)
    ai = _ai(request)

    def work(progress=None) -> UploadResponse:
        """추출 → 저장 → 작업 상태 전이는 서비스가 한다. 실패는 공용 500 핸들러(스트리밍이면 _stream_events)가 처리."""
        return UploadResponse(**docs.run_upload(tracked_id, cfg, data, name, kind, ai, image_ocr, progress))

    if stream:
        return StreamingResponse(_stream_events(f"upload {name!r}", work), media_type="application/x-ndjson")
    return work()


# ------------------------------------------------------------------ IF-02
@router.post("/{doc_id}/summary", response_model=SummaryResponse, summary="IF-02 키워드 분류 및 요약")
def summarize_document(doc_id: int, request: Request, body: SummaryRequest | None = None,
                       stream: bool = Query(False, description="1 이면 진행 상황(조각 메모·구간·최종 요약)을 NDJSON 줄로 보내고 마지막 줄에 결과")):
    cfg = config.get()
    _doc_or_404(doc_id)
    body = body or SummaryRequest()
    ai = _ai(request)
    if stream:
        work = lambda progress: _summarize(doc_id, ai, cfg, body, progress)   # noqa: E731
        return StreamingResponse(_stream_events(f"summary {doc_id}", work), media_type="application/x-ndjson")
    return _summarize(doc_id, ai, cfg, body)


def _summarize(doc_id: int, ai, cfg: dict, body: SummaryRequest, on_progress=None) -> SummaryResponse:
    """한 번에 한 파일: 파이프라인을 점유하고 통째로 처리 (변환·인식·OCR·임베딩·요약 직렬, D24).
    스트리밍(?stream=1)이면 이 함수가 스트림 스레드에서 돈다."""
    jobstore.wait_acquire_pipeline()
    try:
        result = pipeline.run_summary(doc_id, normalize_llm(body.llm), body.mode, ai, cfg, on_progress)
        return SummaryResponse(**result)
    finally:
        jobstore.release_pipeline()


# ------------------------------------------------------------------ IF-03
@router.get("", response_model=ListResponse, summary="IF-03 문서 목록·검색 (문서명·키워드)")
def list_documents(request: Request, q: str | None = None, page: int = Query(1, ge=1)):
    size = int(config.get().get("search", {}).get("page_size", 10))
    rows, total = db.list_documents(q, page, size, _ai(request).embed_model())   # 행 = 요약 결과 (문서 × 방식)
    kws = db.keywords_for_results([(d["id"], d["summary_mode"]) for d in rows if d["summary_mode"]])   # 한 번에
    items = [ListItem(document_id=d["id"], file_name=d["file_name"], created_at=d["created_at"],
                      page_count=d["page_count"], keywords=kws.get((d["id"], d["summary_mode"]), []),
                      summarized=d["summary_mode"] is not None, mode=d["summary_mode"],
                      summarized_at=d["summarized_at"], result_count=d["result_count"], doc_modes=d["doc_modes"],
                      index_status=d["index_state"], index_error=d["index_error"] if d["index_state"] == "failed" else None)
             for d in rows]
    return ListResponse(items=items, total=total, page=page, page_size=size)


# ------------------------------------------------------------------ IF-04
@router.get("/{doc_id}", response_model=DocumentDetail, summary="IF-04 문서 상세 (원문·요약·키워드)")
def detail(doc_id: int, mode: SummaryMode | None = Query(None, description="볼 요약 방식. 생략하거나 그 방식 결과가 없으면 가장 최근 결과")):
    d = _doc_or_404(doc_id)
    pages = db.get_pages(doc_id)
    s = (db.get_summary(doc_id, mode) if mode else None) or db.get_summary(doc_id)
    return DocumentDetail(
        document_id=d["id"], file_name=d["file_name"], file_size=d["file_size"], file_type=d["file_type"],
        page_count=d["page_count"], ocr_used=bool(d["ocr_used"]), ocr_model=d["ocr_model"], created_at=d["created_at"],
        text="\n\n".join(p["text"] for p in pages), pages=pages,
        summary={k: s[k] for k in ("overview", "key_points", "conclusion", "mode", "sections")} if s else None,
        modes=db.summary_modes(doc_id),
        keywords=db.get_keywords(doc_id, s["mode"]) if s else [], llm=s["llm"] if s else None,
        llm_model=s["llm_model"] if s else None)


@router.get("/{doc_id}/file", summary="미리보기용 파일 (PDF·이미지는 원본, HWP·Office 는 변환 PDF)")
def original(doc_id: int):
    d = _doc_or_404(doc_id)
    if d["file_type"] in ("hwp", "office"):
        pdf = docs.ensure_preview_pdf(d, config.get())        # 사이드카가 없으면 지금 변환해 저장
        return FileResponse(pdf, media_type="application/pdf", filename=f"{Path(d['file_name']).stem}.pdf")
    path = docs.original_file(d)
    media = mimetypes.guess_type(d["file_name"])[0] or "application/octet-stream"
    return FileResponse(path, media_type=media, filename=d["file_name"])


# ------------------------------------------------------------------ IF-05
@router.get("/{doc_id}/download", summary="IF-05 요약 파일 다운로드 (txt | pdf)")
def download(doc_id: int, format: str = Query("txt", pattern="^(txt|pdf)$"),
             mode: SummaryMode | None = Query(None, description="내려받을 요약 방식. 생략하면 가장 최근 결과")):
    d = _doc_or_404(doc_id)
    s = db.get_summary(doc_id, mode)
    if not s:
        if mode and db.get_summary(doc_id):
            raise NotFound(f"summary {doc_id}/{mode}")
        raise SummaryNotReady("요약 전 문서")
    lines = export.summary_lines(d, s, db.get_keywords(doc_id, s["mode"]), s["llm_model"])
    data = export.to_txt(lines) if format == "txt" else export.to_pdf(lines)
    fname = f"{Path(d['file_name']).stem}_summary.{format}"
    media = "text/plain; charset=utf-8" if format == "txt" else "application/pdf"
    disp = f"attachment; filename=\"summary.{format}\"; filename*=UTF-8''{quote(fname)}"   # 한글 파일명
    return Response(data, media_type=media, headers={"Content-Disposition": disp})


# ------------------------------------------------------------------ 요약 결과 삭제 (v0.22)
@router.delete("/{doc_id}", response_model=DeleteResponse, summary="요약 결과 삭제 (마지막 결과면 업로드 파일·원문·색인까지)")
def delete(doc_id: int, mode: SummaryMode | None = Query(None, description="지울 요약 방식. 생략하면 문서 전체(요약 전 문서 포함)")):
    try:
        doc = db.delete_result(doc_id, mode)
    except KeyError as e:
        raise NotFound(str(e)) from e
    if doc is not None:                                        # 문서까지 지웠으면 디스크의 원본·변환 PDF 도 정리 (용량)
        docs.remove_files(config.get(), doc)
    log.info("delete document=%s mode=%s document_deleted=%s", doc_id, mode, doc is not None)
    return DeleteResponse(document_id=doc_id, mode=mode, document_deleted=doc is not None)
