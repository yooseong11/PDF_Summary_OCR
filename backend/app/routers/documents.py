"""문서 API: IF-01 업로드·추출, IF-02 요약, IF-03 목록·검색, IF-04 상세, IF-05 다운로드."""
from __future__ import annotations

import logging
import mimetypes
import uuid
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, File, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response

from .. import config, db
from ..errors import AppError, NotFound
from ..schemas import (DocumentDetail, ListItem, ListResponse, SummaryRequest, SummaryResponse, UploadResponse)
from ..services import export, extract, hwp, progress, search, summarize
from ..services.ai import normalize_llm

JOB_ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"                      # 진행 조회용 ID (클라이언트가 만든 UUID 등)

router = APIRouter(prefix="/api/documents", tags=["documents"])
log = logging.getLogger("pdfbrief.api")


def _ai(request: Request):
    return request.app.state.ai


def _doc_or_404(doc_id: int) -> dict:
    d = db.get_document(doc_id)
    if not d:
        raise NotFound(f"document {doc_id}")
    return d


@router.get("/progress/{job_id}", summary="현재 페이지 처리 상태")
async def processing_progress(job_id: str):
    return progress.get(job_id)


# ------------------------------------------------------------------ IF-01
@router.post("", response_model=UploadResponse, summary="IF-01 업로드 및 텍스트·OCR 추출")
def upload(request: Request, file: UploadFile = File(...), job_id: str | None = Query(None, max_length=64, pattern=JOB_ID_PATTERN)):
    cfg = config.get()
    data = file.file.read()
    name = Path(file.filename or "upload").name
    kind = extract.validate(data, name, cfg)
    try:
        pages, ocr_model, took, converted = extract.extract(data, kind, _ai(request), cfg, progress.reporter(job_id))
    finally:
        progress.clear(job_id)

    up_dir = config.resolve(cfg.get("storage", {}).get("data_dir", "data")) / "uploads"
    up_dir.mkdir(parents=True, exist_ok=True)
    stored = up_dir / f"{uuid.uuid4().hex}{Path(name).suffix.lower()}"
    stored.write_bytes(data)                                  # 원본은 항상 그대로 보관
    if converted is not None:                                 # HWP: 변환 PDF 를 <uuid>.pdf 로 함께 저장 (미리보기용)
        extract.preview_path(stored, kind).write_bytes(converted)
    doc_id = db.create_document(name, stored, len(data), kind, pages, ocr_model, round(took, 2))
    ocr_pages = [p["page_no"] for p in pages if p["source"] == "ocr"]
    log.info("upload document=%s file=%r pages=%d ocr_pages=%s extract=%.2fs", doc_id, name, len(pages), ocr_pages, took)
    return UploadResponse(document_id=doc_id, file_name=name, page_count=len(pages), ocr_used=bool(ocr_pages),
                          ocr_pages=ocr_pages, extract_s=round(took, 2))


# ------------------------------------------------------------------ IF-02
@router.post("/{doc_id}/summary", response_model=SummaryResponse, summary="IF-02 키워드 분류 및 요약")
def summarize_document(doc_id: int, request: Request, background: BackgroundTasks, body: SummaryRequest | None = None,
                       job_id: str | None = Query(None, max_length=64, pattern=JOB_ID_PATTERN)):
    cfg = config.get()
    _doc_or_404(doc_id)
    llm = normalize_llm((body or SummaryRequest()).llm)
    pages = db.get_pages(doc_id)
    ai = _ai(request)
    try:
        summary, keywords, model, took = summarize.summarize(pages, llm, ai, cfg, progress.reporter(job_id))
    finally:
        progress.clear(job_id)
    db.save_summary(doc_id, summary, keywords, llm, model, round(took, 2))
    background.add_task(search.index_safely, doc_id, ai, cfg)          # 유사 문서 검색용 색인 (응답 후)
    log.info("summary document=%s llm=%s model=%s keywords=%d elapsed=%.2fs", doc_id, llm, model, len(keywords), took)
    return SummaryResponse(document_id=doc_id, summary=summary, keywords=keywords, llm=llm, llm_model=model,
                           elapsed_s=round(took, 2))


# ------------------------------------------------------------------ IF-03
@router.get("", response_model=ListResponse, summary="IF-03 문서 목록·검색 (문서명·키워드)")
def list_documents(q: str | None = None, page: int = Query(1, ge=1)):
    size = int(config.get().get("search", {}).get("page_size", 10))
    rows, total = db.list_documents(q, page, size)
    ids = [d["id"] for d in rows]
    kws, done = db.keywords_for(ids), db.summarized_ids(ids)         # 문서마다 따로 조회하지 않고 한 번에
    items = [ListItem(document_id=d["id"], file_name=d["file_name"], created_at=d["created_at"],
                      page_count=d["page_count"], keywords=kws.get(d["id"], []), summarized=d["id"] in done)
             for d in rows]
    return ListResponse(items=items, total=total, page=page, page_size=size)


# ------------------------------------------------------------------ IF-04
@router.get("/{doc_id}", response_model=DocumentDetail, summary="IF-04 문서 상세 (원문·요약·키워드)")
def detail(doc_id: int):
    d = _doc_or_404(doc_id)
    pages = db.get_pages(doc_id)
    s = db.get_summary(doc_id)
    return DocumentDetail(
        document_id=d["id"], file_name=d["file_name"], file_size=d["file_size"], file_type=d["file_type"],
        page_count=d["page_count"], ocr_used=bool(d["ocr_used"]), ocr_model=d["ocr_model"], created_at=d["created_at"],
        text="\n\n".join(p["text"] for p in pages), pages=pages,
        summary={k: s[k] for k in ("overview", "key_points", "conclusion")} if s else None,
        keywords=db.get_keywords(doc_id), llm=s["llm"] if s else None, llm_model=s["llm_model"] if s else None)


@router.get("/{doc_id}/file", summary="미리보기용 파일 (PDF·이미지는 원본, HWP 는 변환 PDF)")
def original(doc_id: int):
    d = _doc_or_404(doc_id)
    path = Path(d["stored_path"])
    if d["file_type"] == "hwp":
        pdf = extract.preview_path(path, "hwp")
        if not pdf.exists():                                  # 사이드카가 없으면(예: 수동 삭제) 지금 변환해 저장
            if not path.exists():
                raise NotFound("원본 파일이 없음")
            pdf.write_bytes(hwp.to_pdf(path.read_bytes(), path.suffix, config.get())[0])
        return FileResponse(pdf, media_type="application/pdf", filename=f"{Path(d['file_name']).stem}.pdf")
    if not path.exists():
        raise NotFound("원본 파일이 없음")
    media = mimetypes.guess_type(d["file_name"])[0] or "application/octet-stream"
    return FileResponse(path, media_type=media, filename=d["file_name"])


# ------------------------------------------------------------------ IF-05
@router.get("/{doc_id}/download", summary="IF-05 요약 파일 다운로드 (txt | pdf)")
def download(doc_id: int, format: str = Query("txt", pattern="^(txt|pdf)$")):
    d = _doc_or_404(doc_id)
    s = db.get_summary(doc_id)
    if not s:
        raise AppError("요약 전 문서", message="아직 요약하지 않은 문서입니다.")
    lines = export.summary_lines(d, s, db.get_keywords(doc_id), s["llm_model"])
    data = export.to_txt(lines) if format == "txt" else export.to_pdf(lines)
    fname = f"{Path(d['file_name']).stem}_summary.{format}"
    media = "text/plain; charset=utf-8" if format == "txt" else "application/pdf"
    disp = f"attachment; filename=\"summary.{format}\"; filename*=UTF-8''{quote(fname)}"   # 한글 파일명
    return Response(data, media_type=media, headers={"Content-Disposition": disp})
