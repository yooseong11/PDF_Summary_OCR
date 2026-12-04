"""요약 작업 큐 API + 실시간 상태 WS (유일한 실시간 경로).

- POST /api/jobs: 추출까지 끝난 작업을 요약 큐에 이어붙이고 즉시 반환 (없으면 새로 등록)
- GET /api/jobs: 대기중·실행중 우선 + 최근 완료/실패 (디버그·확인용)
- GET /api/jobs/{job_id}: 단건 조회
- WS /api/ws/jobs: 상태 브로드캐스트 (작업 상태가 바뀔 때 전송, `watch: all`/`subscribe_doc`).
  서버는 변화가 없으면 아무것도 만들지 않는다 (jobs.subscribe 알림을 기다림). 화면은 WS 가 조용하면 HTTP 폴링으로 메꾼다.
  업로드도 작업이다: IF-01 시작 시 uploading 으로 등록 → 추출 진행률 기록 → 완료 시 문서 연결(extracted).
"""
from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect

from .. import db
from ..deps import get_ai, get_cfg
from ..schemas import JobCreate, JobInfo, JobListResponse
from ..services import jobs as jobstore
from ..services.ai import normalize_llm

router = APIRouter(tags=["jobs"])
log = logging.getLogger("pdfbrief.jobs")

WS_COALESCE_S = 0.1          # 알림이 몰아칠 때(생성 중 글자 조각) 묶어서 한 번만 보내는 간격
WS_IDLE_S = 30.0             # 알림이 없어도 이 간격으로 한 번 깨어나 확인 (보내는 건 바뀌었을 때만)


@router.post("/api/jobs", response_model=JobInfo, summary="요약 작업 등록 (비동기)")
def create_job(body: JobCreate, ai=Depends(get_ai), cfg: dict = Depends(get_cfg)):
    d = db.get_document(body.document_id)
    if not d:
        from ..errors import NotFound
        raise NotFound(f"document {body.document_id}")
    llm = normalize_llm(body.llm)
    job = jobstore.adopt(body.document_id, body.mode, llm, cfg=cfg)
    if job is not None:
        log.info("job %s document=%s mode=%s queued (adopted)", job["job_id"], body.document_id, body.mode)
        return job
    job = jobstore.find_active(body.document_id, body.mode)
    if job is not None:   # 같은 문서·방식이 이미 돌고 있으면 새로 만들지 않고 그걸 돌려준다
        log.info("job %s document=%s mode=%s already active (reused)", job["job_id"], body.document_id, body.mode)
        return job
    job = jobstore.create_job(body.document_id, d["file_name"], body.mode, llm, ai, cfg=cfg)
    log.info("job %s document=%s mode=%s queued (fresh)", job["job_id"], body.document_id, body.mode)
    return job


@router.get("/api/jobs", response_model=JobListResponse, summary="작업 목록 (대기열)")
def list_jobs():
    items, active = jobstore.list_jobs()
    return {"items": items, "total_active": active}


@router.get("/api/jobs/{job_id}", response_model=JobInfo, summary="작업 단건 조회")
def get_job(job_id: str):
    job = jobstore.get_job(job_id)
    if not job:
        from ..errors import NotFound
        raise NotFound(f"job {job_id}")
    return job


@router.get("/api/documents/{doc_id}/active-job", response_model=JobInfo | None,
            summary="문서의 진행중 작업 (이어보기용)")
def active_job(doc_id: int):
    return jobstore.active_for_document(doc_id)


@router.get("/api/jobs/{job_id}/draft-tail", summary="따라가기용 최종 요약 꼬리 (새 글자만)")
def job_draft_tail(job_id: str, since: int = 0):
    """progress.draft 중 since 이후 추가분만 돌려준다. len 은 전체 길이.
    draft 가 잘려(since 가 범위를 벗어나면) 처음부터 다시 준다. done 이면 끝."""
    from ..errors import NotFound
    job = jobstore.get_job(job_id)
    if not job:
        raise NotFound(f"job {job_id}")
    draft = (job.get("progress") or {}).get("draft") or ""
    s = max(0, since)
    if s > len(draft):
        s = 0                                              # 잘림(DRAFT_MAX 윈도우)·재시작 → 처음부터
    return {"text": draft[s:], "len": len(draft),
            "done": job.get("status") in ("done", "failed")}


@router.websocket("/api/ws/jobs")
async def jobs_ws(ws: WebSocket):
    await ws.accept()
    subs_jobs: set[str] | None = None   # None = 전체
    subs_docs: set[int] | None = None
    last = ""

    async def recv_loop():
        nonlocal subs_jobs, subs_docs
        try:
            while True:
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                except (ValueError, TypeError):
                    continue
                if isinstance(msg.get("subscribe"), list):
                    subs_jobs = {str(x) for x in msg["subscribe"]}
                if isinstance(msg.get("subscribe_doc"), list):
                    subs_docs = {int(x) for x in msg["subscribe_doc"] if str(x).lstrip("-").isdigit()}
                if msg.get("watch") == "all":
                    subs_jobs, subs_docs = None, None
                changed.set()                                  # 필터가 바뀌었을 수 있으니 바로 다시 계산
        except WebSocketDisconnect:
            pass
        except Exception:
            log.warning("jobs websocket receive failed", exc_info=True)    # 구독 메시지 처리 오류 — 연결은 끊고 로그를 남긴다

    loop = asyncio.get_running_loop()
    changed = asyncio.Event()
    unsubscribe = jobstore.subscribe(lambda: loop.call_soon_threadsafe(changed.set))   # 워커 스레드에서 불림
    recv = asyncio.create_task(recv_loop())
    try:
        while True:
            changed.clear()                                   # 비운 뒤에 스냅샷을 만든다 — 그 사이 온 변경을 놓치지 않게
            items, active = jobstore.list_jobs()
            if subs_jobs is not None or subs_docs is not None:
                items = [j for j in items
                         if (subs_jobs is not None and j["job_id"] in subs_jobs)
                         or (subs_docs is not None and j["document_id"] in subs_docs)]
            payload = json.dumps({"type": "jobs", "total_active": active, "jobs": items},
                                 ensure_ascii=False)
            if payload != last:
                try:
                    await ws.send_text(payload)
                except Exception:
                    break
                last = payload
            if recv.done():
                break
            waiter = asyncio.create_task(changed.wait())
            await asyncio.wait({waiter, recv}, timeout=WS_IDLE_S, return_when=asyncio.FIRST_COMPLETED)
            waiter.cancel()                                   # 끊기면 recv 가 끝나 같이 깨어난다
            if recv.done():
                break
            await asyncio.sleep(WS_COALESCE_S)
    finally:
        unsubscribe()
        if not recv.done():
            recv.cancel()
        try:
            await ws.close()
        except Exception:
            pass
