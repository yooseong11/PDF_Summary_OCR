"""문서 API: IF-01 업로드·추출, IF-02 요약, IF-03 목록·검색, IF-04 상세, IF-05 다운로드, 요약 결과 삭제 (v0.22)."""
from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import queue
import threading
import time
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse

from .. import config, db
from ..deps import get_ai, get_cfg, get_settings
from ..errors import AppError, InternalError, NotFound, SummaryNotReady
from ..schemas import (AskRequest, AskResponse, DeleteResponse, DocumentDetail, ListItem, ListResponse, SummaryMode, SummaryRequest,
                       SummaryResponse, UploadResponse)
from ..services import ask as ask_service
from ..services import documents as docs
from ..services import execution, export, extract
from ..services import jobs as jobstore
from ..services.ai import normalize_llm

router = APIRouter(prefix="/api/documents", tags=["documents"])
log = logging.getLogger("pdfbrief.api")


def _doc_or_404(doc_id: int) -> dict:
    d = db.get_document(doc_id)
    if not d:
        raise NotFound(f"document {doc_id}")
    return d


# ------------------------------------------------------------------ IF-01
async def _stream_events(what: str, work, cfg):
    """연결 종료는 계산 취소로 전달하고, 소비되지 않는 진행 큐는 제한한다."""
    q: queue.Queue = queue.Queue(maxsize=64)
    control = execution.Control(float(config.settings(cfg).jobs.timeout_s))

    def emit(ev):
        while not control.cancelled.is_set():
            try:
                q.put(ev, timeout=0.1)
                return
            except queue.Full:
                # 느린 소비자에게는 역압력을 주되, 계산 제한 시간을 넘겨 붙잡지 않는다.
                if (not ev.get("done") and control.deadline is not None
                        and time.monotonic() >= control.deadline):
                    return

    def worker():
        try:
            with execution.scope(control):
                result = work(emit).model_dump()
            emit({"done": True, "result": result})
        except AppError as e:
            emit({"done": True, "error": e.payload()["error"]})
        except Exception as e:
            log.exception("streamed %s failed", what)
            emit({"done": True, "error": InternalError(str(e)).payload()["error"]})

    threading.Thread(target=worker, daemon=True).start()
    try:
        while True:
            try:
                ev = q.get_nowait()
            except queue.Empty:
                await asyncio.sleep(0.05)
                continue
            yield json.dumps(ev, ensure_ascii=False) + "\n"
            if ev.get("done"):
                return
    finally:
        control.cancelled.set()


async def _request_work(request, work, cfg):
    control = execution.Control(float(config.settings(cfg).jobs.timeout_s))
    def run():
        with execution.scope(control):
            return work()
    task = asyncio.create_task(asyncio.to_thread(run))
    try:
        while not task.done():
            if await request.is_disconnected():
                from ..errors import TaskCancelled
                raise TaskCancelled()
            await asyncio.wait({task}, timeout=0.1)
        return await task
    finally:
        if not task.done():
            control.cancelled.set()
            task.add_done_callback(lambda done: done.exception() if not done.cancelled() else None)


@router.post("", response_model=UploadResponse, summary="IF-01 업로드 및 텍스트·OCR 추출")
async def upload(request: Request, file: UploadFile = File(...),
           image_ocr: bool | None = Form(None, description="글자가 있는 쪽의 그림(그래프·캡처)도 읽기. 생략하면 설정 기본값(켬) — false 로 문서마다 끌 수 있음"),
           stream: bool = Query(False, description="1 이면 진행 상황을 NDJSON 줄로 보내고 마지막 줄에 결과 (화면 진행 막대용)"),
           ai=Depends(get_ai), cfg: dict = Depends(get_cfg)):
    data = await file.read(int(config.settings(cfg).upload.max_mb * 2**20) + 1)
    name = Path(file.filename or "upload").name
    kind = extract.validate(data, name, cfg)                  # 형식·크기 오류는 스트리밍 전에 일반 오류 응답으로
    tracked = jobstore.create_upload_job(name, ai)            # 알약용: 서버 등록은 요청 도착 즉시
    tracked_id = tracked["job_id"]

    def work(progress=None) -> UploadResponse:
        """차례가 오면 워커가 추출 → 저장 → 작업 상태 전이(서비스)를 하고, 여기서는 끝날 때까지 기다린다 (한 번에 한 파일, FIFO).
        실패는 공용 500 핸들러(스트리밍이면 _stream_events)가 처리."""
        return jobstore.run_extract(tracked_id, lambda: UploadResponse(
            **docs.run_upload(tracked_id, cfg, data, name, kind, ai, image_ocr, progress)))

    if stream:
        return StreamingResponse(_stream_events(f"upload {name!r}", work, cfg), media_type="application/x-ndjson")
    return await _request_work(request, work, cfg)


# ------------------------------------------------------------------ IF-02
@router.post("/{doc_id}/summary", response_model=SummaryResponse, summary="IF-02 키워드 분류 및 요약")
async def summarize_document(request: Request, doc_id: int, body: SummaryRequest | None = None,
                       stream: bool = Query(False, description="1 이면 진행 상황(조각 메모·구간·최종 요약)을 NDJSON 줄로 보내고 마지막 줄에 결과"),
                       ai=Depends(get_ai), cfg: dict = Depends(get_cfg)):
    await asyncio.to_thread(_doc_or_404, doc_id)
    body = body or SummaryRequest()
    if stream:
        work = lambda progress: _summarize(doc_id, ai, cfg, body, progress)   # noqa: E731
        return StreamingResponse(_stream_events(f"summary {doc_id}", work, cfg), media_type="application/x-ndjson")
    return await _request_work(request, lambda: _summarize(doc_id, ai, cfg, body), cfg)


def _summarize(doc_id: int, ai, cfg: dict, body: SummaryRequest, on_progress=None) -> SummaryResponse:
    """한 번에 한 파일: 작업 큐에서 차례가 오면 통째로 처리 (변환·인식·OCR·임베딩·요약 직렬, D24).
    스트리밍(?stream=1)이면 이 함수가 스트림 스레드에서 돌며 워커가 끝나기를 기다린다."""
    job = jobstore.request_summary(doc_id, body.mode, normalize_llm(body.llm), ai, cfg, on_progress=on_progress)
    try:
        return SummaryResponse(**jobstore.wait_summary(job["job_id"], None))
    finally:
        jobstore.unsubscribe_progress(job["job_id"], on_progress)


# ------------------------------------------------------------------ 문서 질문하기
@router.post("/{doc_id}/ask", response_model=AskResponse, summary="문서 질문하기 — 열린 문서 하나를 근거로 답변 (대화는 저장하지 않음)")
async def ask_document(request: Request, doc_id: int, body: AskRequest,
                       stream: bool = Query(False, description="1 이면 생성 중인 답변 조각을 NDJSON 줄({step:'answer', delta})로 보내고 마지막 줄에 결과"),
                       ai=Depends(get_ai), cfg: dict = Depends(get_cfg)):
    await asyncio.to_thread(_doc_or_404, doc_id)

    def work(progress=None) -> AskResponse:
        def on_progress(ev):
            if progress:
                progress({"stage": "answering", "step": "answer", "page": 0, "pages": 0, "delta": ev["delta"]})
        history = [t.model_dump() for t in body.history]
        return AskResponse(**jobstore.run_exclusive(
            lambda: ask_service.run(doc_id, body.question, history, ai, cfg, on_progress)))

    if stream:
        return StreamingResponse(_stream_events(f"ask {doc_id}", work, cfg), media_type="application/x-ndjson")
    return await _request_work(request, work, cfg)


# ------------------------------------------------------------------ IF-03
@router.get("", response_model=ListResponse, summary="IF-03 문서 목록·검색 (문서명·키워드)")
def list_documents(q: str | None = None, page: int = Query(1, ge=1), ai=Depends(get_ai), settings=Depends(get_settings)):
    size = settings.search.page_size
    rows, total = db.list_documents(q, page, size, ai.embed_model())   # 행 = 요약 결과 (문서 × 방식)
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
def detail(doc_id: int, mode: SummaryMode | None = Query(None, description="볼 요약 방식. 생략하거나 그 방식 결과가 없으면 가장 최근 결과"),
           ai=Depends(get_ai)):
    d = _doc_or_404(doc_id)
    pages = db.get_pages(doc_id)
    s = (db.get_summary(doc_id, mode) if mode else None) or db.get_summary(doc_id)
    idx = db.index_state(doc_id, ai.embed_model())
    return DocumentDetail(
        document_id=d["id"], file_name=d["file_name"], file_size=d["file_size"], file_type=d["file_type"],
        page_count=d["page_count"], ocr_used=bool(d["ocr_used"]), ocr_model=d["ocr_model"], created_at=d["created_at"],
        text="\n\n".join(p["text"] for p in pages), pages=pages,
        summary={k: s[k] for k in ("overview", "key_points", "conclusion", "mode", "sections")} if s else None,
        modes=db.summary_modes(doc_id),
        keywords=db.get_keywords(doc_id, s["mode"]) if s else [], llm=s["llm"] if s else None,
        llm_model=s["llm_model"] if s else None,
        index_status=idx["status"], index_error=idx["error"])


@router.get("/{doc_id}/file", summary="미리보기용 파일 (PDF·이미지는 원본, HWP·Office 는 변환 PDF)")
def original(doc_id: int, cfg: dict = Depends(get_cfg)):
    d = _doc_or_404(doc_id)
    if d["file_type"] in ("hwp", "office"):
        pdf = docs.ensure_preview_pdf(d, cfg)        # 사이드카가 없으면 지금 변환해 저장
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
def delete(doc_id: int, mode: SummaryMode | None = Query(None, description="지울 요약 방식. 생략하면 문서 전체(요약 전 문서 포함)"),
           cfg: dict = Depends(get_cfg)):
    doc = docs.delete_result(doc_id, mode, cfg)
    log.info("delete document=%s mode=%s document_deleted=%s", doc_id, mode, doc is not None)
    return DeleteResponse(document_id=doc_id, mode=mode, document_deleted=doc is not None)
