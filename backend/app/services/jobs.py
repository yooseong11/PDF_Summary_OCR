"""작업 큐: 워커 스레드 하나가 FIFO 큐 하나에서 추출·요약을 차례로 실행한다.

정책: 파일 하나 통째(변환·인식·OCR·임베딩·요약)가 하나의 작업이며, 한 번에 한 파일만 돈다.
'겹치지 않음'과 'FIFO'는 판정 코드가 아니라 구조(워커 1개, 큐 1개)로 보장된다.
업로드 추출(IF-01)과 동기 요약(IF-02 직접 호출)은 submit() 으로 큐에 넣고 결과를 기다린다 —
응답 형식은 예전과 같다. 요약 작업(POST /api/jobs)은 기다리지 않는다.
단일 uvicorn 프로세스(기본 실행 방식) 기준이며, 재시작 내성은 목표가 아니다.
끝난 작업(done·failed)은 최근 KEEP_FINISHED 건만 메모리에 둔다.
"""
from __future__ import annotations

import logging
import queue
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any

from .. import config
from ..errors import AppError, InternalError
from . import pipeline

log = logging.getLogger("pdfbrief.jobs")

ACTIVE = ("uploading", "extracting", "waiting", "queued", "running")   # 파이프라인을 쓰는 중이거나 차례를 기다리는 상태
FINISHED = ("done", "failed")
KEEP_FINISHED = 200                     # 메모리에 남기는 끝난 작업 수 (넘으면 오래된 것부터 지움)
DRAFT_MAX = 20000                       # 생성 중 최종 요약 글을 쌓는 최대 글자 (WS 스냅샷 크기 제한)


@dataclass
class _Task:
    fn: Callable[[], Any]
    future: Future
    job_id: str | None = None           # 작업 레코드가 있는 일이면 그 ID (동기 IF-02 는 레코드 없음)


_job_lock = threading.Lock()
_jobs: dict[str, dict] = {}
_pending: queue.Queue = queue.Queue()   # _Task, 들어온 순서대로 처리
_worker: threading.Thread | None = None
_busy = 0                               # 큐에 있거나 실행중인 일의 수 (레코드 없는 동기 호출 포함)
_listeners: set[Callable[[], None]] = set()   # 작업 상태가 바뀔 때 부르는 곳 (WS 가 구독, 스레드 안전해야 함)


def subscribe(cb: Callable[[], None]) -> Callable[[], None]:
    """작업 상태가 바뀔 때마다 cb() 를 부른다 (어느 스레드에서든 불릴 수 있으니 가볍고 스레드 안전하게).
    돌려주는 함수로 구독을 푼다."""
    with _job_lock:
        _listeners.add(cb)

    def unsubscribe() -> None:
        with _job_lock:
            _listeners.discard(cb)
    return unsubscribe


def _notify() -> None:
    """(락 밖에서) 구독자에게 '바뀌었다'만 알린다. 구독자 오류가 작업 처리를 막지 않게 로그만 남긴다."""
    with _job_lock:
        cbs = list(_listeners)
    for cb in cbs:
        try:
            cb()
        except Exception:
            log.warning("job listener failed", exc_info=True)


def reset() -> None:
    """테스트용: 대기열과 작업 기록을 비운다 (실행 중인 워커는 둔다)."""
    global _busy
    with _job_lock:
        _jobs.clear()
        _busy = 0
    while True:
        try:
            _pending.get_nowait()
        except queue.Empty:
            break
    _notify()


def submit(fn: Callable[[], Any], job_id: str | None = None) -> Future:
    """일을 큐 끝에 넣는다. 워커가 차례가 되면 fn() 을 실행하고, 결과나 예외를 Future 에 담는다."""
    global _busy
    fut: Future = Future()
    with _job_lock:
        _busy += 1
    _pending.put(_Task(fn, fut, job_id))
    _ensure_worker()
    return fut


def run_exclusive(fn: Callable[[], Any]) -> Any:
    """동기 호출용: 차례가 오면 워커에서 fn() 을 실행하고 끝날 때까지 기다려 결과를 돌려준다 (예외는 그대로 올림)."""
    return submit(fn).result()


# ------------------------------------------------------------------ 작업 만들기
def create_job(document_id: int, file_name: str, mode: str, llm: str, ai, cfg: dict | None = None) -> dict:
    job_id = uuid.uuid4().hex[:12]
    now = time.time()
    job = {
        "job_id": job_id,
        "document_id": document_id,
        "file_name": file_name,
        "mode": mode,
        "llm": llm,
        "status": "queued",
        "progress": None,
        "result": None,
        "error": None,
        "created_at": now,
        "started_at": None,
        "finished_at": None,
        "ai": ai,  # 워커가 요약에 사용 (LocalAI 내부 lock 으로 직렬화)
        "cfg": cfg,  # 워커가 요약에 쓸 설정 (없으면 config.get() — 레코드를 직접 넣는 테스트용 폴백)
    }
    with _job_lock:
        _jobs[job_id] = job
    _notify()
    submit(lambda: _run_job(job_id), job_id)
    return _public(job)


def _public(job: dict) -> dict:
    return {k: job.get(k) for k in (
        "job_id", "document_id", "file_name", "mode", "llm", "status",
        "progress", "result", "error", "created_at", "started_at", "finished_at")}


def create_upload_job(file_name: str, ai) -> dict:
    """IF-01 시작 시 등록 (문서 ID는 추출 완료 후 연결). 요약 모드는 시작하기 때 정해진다.
    파이프라인에 뭐라도 있으면 waiting 으로 둔다 (실제 차례는 큐 순서가 정하고, 워커가 시작하면 uploading)."""
    job_id = uuid.uuid4().hex[:12]
    now = time.time()
    with _job_lock:
        blocked = _busy > 0 or any(j["status"] in ACTIVE for j in _jobs.values())
        initial = "waiting" if blocked else "uploading"
        job = {
            "job_id": job_id,
            "document_id": None,
            "file_name": file_name,
            "mode": "default",
            "llm": "local",
            "status": initial,
            "progress": {"stage": initial},
            "result": None,
            "error": None,
            "created_at": now,
            "started_at": now,
            "finished_at": None,
            "ai": ai,
        }
        _jobs[job_id] = job
    _notify()
    return _public(job)


def run_extract(job_id: str, fn: Callable[[], Any]) -> Any:
    """업로드 추출을 큐에 넣고 끝날 때까지 기다려 결과를 돌려준다 (IF-01 은 추출이 끝나야 응답).
    워커가 시작하면 waiting → uploading. 실패는 fn 이 작업을 failed 로 표시하고 예외를 올린다."""
    def body():
        with _job_lock:
            job = _jobs.get(job_id)
            if job and job["status"] == "waiting":
                job["status"] = "uploading"
                job["progress"] = {"stage": "uploading"}
        _notify()
        return fn()
    return submit(body, job_id).result()


# ------------------------------------------------------------------ 조회·갱신
def active_for_document(document_id: int, mode: str | None = None) -> dict | None:
    """그 문서(mode 가 있으면 그 방식)의 진행중(queued/running) 작업 1건 (가장 먼저 만든 것)."""
    with _job_lock:
        cands = [j for j in _jobs.values()
                 if j["document_id"] == document_id and (mode is None or j["mode"] == mode)
                 and j["status"] in ("queued", "running")]
        if not cands:
            return None
        return _public(min(cands, key=lambda j: j["created_at"]))


def find_active(document_id: int, mode: str) -> dict | None:
    """같은 문서·방식으로 진행중인 작업이 있으면 이어쓴다 (중복 요약 방지)."""
    return active_for_document(document_id, mode)


def update_progress(job_id: str, progress: dict) -> None:
    """진행률 갱신. 아직 uploading 이면 extracting 으로도 넘긴다 (첫 이벤트가 오면 추출 시작된 것)."""
    with _job_lock:
        job = _jobs.get(job_id)
        if not job:
            return
        job["progress"] = progress
        if job["status"] == "uploading":
            job["status"] = "extracting"
    _notify()


def link_document(job_id: str, document_id: int, file_name: str) -> None:
    """추출 완료: 문서와 연결하고 요약 대기(extracted)로 둔다."""
    _set(job_id, document_id=document_id, file_name=file_name, status="extracted",
         progress={"stage": "extracted"})


def fail_job(job_id: str, error: dict) -> None:
    _set(job_id, status="failed", finished_at=time.time(), error=error)


def adopt(document_id: int, mode: str, llm: str, cfg: dict | None = None) -> dict | None:
    """추출까지 끝난 작업을 요약 큐에 이어붙인다 (없으면 None → 새로 만든다).
    FIFO 는 큐에 들어간 순서다 (업로드 시작 시각이 아니라 지금 들어온 순서)."""
    with _job_lock:
        cands = [j for j in _jobs.values()
                 if j["document_id"] == document_id and j["status"] == "extracted"]
    if not cands:
        return None
    cands.sort(key=lambda j: j["created_at"], reverse=True)
    job = cands[0]
    _set(job["job_id"], mode=mode, llm=llm, cfg=cfg, status="queued", error=None, progress={"stage": "queued"})
    submit(lambda: _run_job(job["job_id"]), job["job_id"])
    with _job_lock:
        return _public(_jobs[job["job_id"]])


def get_job(job_id: str) -> dict | None:
    with _job_lock:
        job = _jobs.get(job_id)
        return _public(job) if job else None


def list_jobs(limit_recent: int = 20) -> tuple[list[dict], int]:
    """활성(uploading/extracting/queued/running) + 추출만 된 것 + 최근 완료/실패 N건."""
    with _job_lock:
        jobs = list(_jobs.values())
    active = [j for j in jobs if j["status"] in ACTIVE]
    waiting = [j for j in jobs if j["status"] == "extracted"]
    recent = [j for j in jobs if j["status"] in FINISHED]
    active.sort(key=lambda j: j["created_at"])
    waiting.sort(key=lambda j: j["created_at"], reverse=True)
    recent.sort(key=lambda j: j["finished_at"] or 0, reverse=True)
    items = [_public(j) for j in active + waiting + recent[:limit_recent]]
    return items, len(active)


def _evict_finished() -> None:
    """(락 안에서) 끝난 작업이 KEEP_FINISHED 를 넘으면 오래 전에 끝난 것부터 지운다. 진행중·추출만 된 작업은 건드리지 않는다."""
    finished = [j for j in _jobs.values() if j["status"] in FINISHED]
    extra = len(finished) - KEEP_FINISHED
    if extra > 0:
        finished.sort(key=lambda j: j["finished_at"] or 0)
        for j in finished[:extra]:
            del _jobs[j["job_id"]]


def _set(job_id: str, **fields) -> None:
    with _job_lock:
        job = _jobs.get(job_id)
        if not job:
            return
        job.update(fields)
        if job["status"] in FINISHED:
            _evict_finished()
    _notify()


# ------------------------------------------------------------------ 워커
def _progress_cb(job_id: str) -> Callable[[dict], None]:
    """summarize() 진행 알림 → 작업 progress (WS 스냅샷으로 화면에 감).
    알림 형식은 IF-02 ?stream=1 과 같다: {"step": "note"|"section"|"final", "page", "pages", "title"?, "delta"?}.
    최종 단계의 delta(생성 중인 JSON 조각)는 progress["draft"] 에 이어 붙이고, delta 없는 final(시도 시작)은 draft 를 비운다.
    draft 를 읽고 쓰는 것을 한 번의 락 안에서 한다 (따로 하면 그 사이 다른 갱신을 덮어쓴다)."""
    def _cb(p: dict) -> None:
        step = p.get("step")
        cur = {"stage": "summarizing", "step": step, "page": p.get("page", 0), "pages": p.get("pages", 0)}
        if p.get("title"):
            cur["title"] = p["title"]
        with _job_lock:
            job = _jobs.get(job_id)
            if not job:
                return
            if step == "final":
                draft = (job.get("progress") or {}).get("draft", "")
                cur["draft"] = (draft + p["delta"])[-DRAFT_MAX:] if "delta" in p else ""
            job["progress"] = cur
        _notify()
    return _cb


def _ensure_worker() -> None:
    """워커 스레드가 없거나 죽었으면 새로 띄운다 (일을 넣을 때마다 부른다)."""
    global _worker
    with _job_lock:
        if _worker is not None and _worker.is_alive():
            return
        _worker = threading.Thread(target=_worker_loop, daemon=True, name="job-worker")
        _worker.start()


def _worker_loop() -> None:
    global _busy
    while True:
        task = _pending.get()
        try:
            task.future.set_result(task.fn())
        except Exception as e:                      # 예상 못 한 오류가 워커를 죽이지 않게 — 그 일만 실패로
            task.future.set_exception(e)
            if task.job_id:
                _fail_if_unfinished(task.job_id, e)
        finally:
            with _job_lock:
                _busy = max(0, _busy - 1)


def _fail_if_unfinished(job_id: str, e: Exception) -> None:
    """일이 예외로 끝났는데 작업이 아직 끝난 상태가 아니면 실패로 표시한다 (이미 failed 면 그 오류를 덮어쓰지 않음)."""
    with _job_lock:
        job = _jobs.get(job_id)
        if not job or job["status"] in FINISHED:
            return
    if not isinstance(e, AppError):
        log.exception("job %s failed unexpectedly", job_id)
    err = (e if isinstance(e, AppError) else InternalError(str(e))).payload()["error"]
    fail_job(job_id, err)


def _run_job(job_id: str) -> None:
    with _job_lock:
        job = _jobs.get(job_id)
    if not job:
        return
    _set(job_id, status="running", started_at=time.time(), progress={"stage": "summarizing"})
    try:
        result = pipeline.run_summary(job["document_id"], job["llm"], job["mode"], job["ai"], job.get("cfg") or config.get(),
                                      on_progress=_progress_cb(job_id))
        _set(job_id, status="done", finished_at=time.time(),
             progress={"stage": "done"}, result=result)
    except Exception as e:  # AppError 는 payload 로, 그 외는 INTERNAL 로
        if not isinstance(e, AppError):
            log.exception("summary job %s failed", job_id)
        err = (e if isinstance(e, AppError) else InternalError(str(e))).payload()["error"]
        _set(job_id, status="failed", finished_at=time.time(), error=err)
