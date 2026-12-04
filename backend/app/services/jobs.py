"""요약 작업 큐 (메모리 FIFO + 단일 워커 + 파이프라인 전역 직렬화).

정책: 파일 하나 통째(변환·인식·OCR·임베딩·요약)가 하나의 작업이며, 한 번에 한 파일만 돈다.
추출(요청·스트리밍 스레드)과 요약(워커 스레드·동기 IF-02 직접 호출)은 서로 겹치지 않고,
대기 작업은 큐 진입 순 FIFO 로 차례를 받는다 (요약 queued_at·추출 created_at).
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

from .. import config
from ..errors import AppError, InternalError
from . import pipeline

log = logging.getLogger("pdfbrief.jobs")

ACTIVE = ("uploading", "extracting", "waiting", "queued", "running")   # 파이프라인을 쓰는 중이거나 차례를 기다리는 상태
EXTRACT_ACTIVE = ("uploading", "extracting")
FINISHED = ("done", "failed")
KEEP_FINISHED = 200                     # 메모리에 남기는 끝난 작업 수 (넘으면 오래된 것부터 지움)
DRAFT_MAX = 20000                       # 생성 중 최종 요약 글을 쌓는 최대 글자 (WS 스냅샷 크기 제한)

_job_lock = threading.Lock()
_jobs: dict[str, dict] = {}
_pending: queue.Queue = queue.Queue()
_worker: threading.Thread | None = None
_external_active = 0  # 작업 레코드 없이 파이프라인을 점유중인 동기 호출 수 (IF-02 직접 호출용)


def _order_key(job: dict) -> float:
    """FIFO 순서 키: 요약(queued)은 워커 큐 진입 시각, 추출 대기는 업로드 도착 시각.
    adopt 로 다시 큐에 들어간 작업은 created_at 이 아니라 지금 들어온 순서로 따진다 —
    created_at 으로 따지면 워커가 꺼낸 head 와 큐 순서가 어긋나 영원히 교착된다."""
    if job["status"] == "queued":
        return job.get("queued_at", job["created_at"])
    return job["created_at"]


def reset() -> None:
    """테스트용: 대기열과 작업 기록을 비운다 (실행 중인 워커는 둔다)."""
    global _external_active
    with _job_lock:
        _jobs.clear()
        _external_active = 0
    while True:
        try:
            _pending.get_nowait()
        except queue.Empty:
            break


# ------------------------------------------------------------------ 파이프라인 점유 (동기 IF-02)
def acquire_pipeline() -> bool:
    """동기 호출(IF-02 직접 호출) 진입용: 파이프라인이 완전히 비었을 때만 True 와 함께
    점유 표시를 남긴다. 같은 락 안에서 판정+점유하므로 두 호출이 동시에 통과하지 않는다.
    반드시 release_pipeline() 과 짝지어 쓴다."""
    global _external_active
    with _job_lock:
        if _external_active > 0:
            return False
        if any(j["status"] in ACTIVE for j in _jobs.values()):
            return False
        _external_active += 1
        return True


def release_pipeline() -> None:
    """acquire_pipeline() 으로 잡은 점유를 푼다 (finally 에서 호출)."""
    global _external_active
    with _job_lock:
        _external_active = max(0, _external_active - 1)


def wait_acquire_pipeline() -> None:
    """파이프라인이 빌 때까지 기다렸다가 점유한다 (동기 IF-02 직접 호출용)."""
    while not acquire_pipeline():
        time.sleep(1.0)


# ------------------------------------------------------------------ 작업 만들기
def create_job(document_id: int, file_name: str, mode: str, llm: str, ai) -> dict:
    job_id = uuid.uuid4().hex[:12]
    now = time.time()
    job = {
        "job_id": job_id,
        "document_id": document_id,
        "file_name": file_name,
        "mode": mode,
        "llm": llm,
        "status": "queued",
        "queued_at": now,   # 요약 FIFO 기준 (워커 큐 진입 시각 — created_at 은 파이프라인 시작 시각)
        "progress": None,
        "result": None,
        "error": None,
        "created_at": now,
        "started_at": None,
        "finished_at": None,
        "ai": ai,  # 워커가 요약에 사용 (LocalAI 내부 lock 으로 직렬화)
    }
    with _job_lock:
        _jobs[job_id] = job
    _pending.put(job_id)
    _ensure_worker()
    return _public(job)


def _public(job: dict) -> dict:
    return {k: job.get(k) for k in (
        "job_id", "document_id", "file_name", "mode", "llm", "status",
        "progress", "result", "error", "created_at", "started_at", "finished_at")}


def create_upload_job(file_name: str, ai) -> dict:
    """IF-01 시작 시 등록 (문서 ID는 추출 완료 후 연결). 요약 모드는 시작하기 때 정해진다.
    파이프라인에 뭐라도 있으면 waiting 으로 두어 FIFO 순서를 지킨다 (한 번에 한 파일)."""
    job_id = uuid.uuid4().hex[:12]
    now = time.time()
    with _job_lock:
        blocked = any(j["status"] in ACTIVE for j in _jobs.values())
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
    _ensure_worker()
    return _public(job)


# ------------------------------------------------------------------ 차례 (전체 FIFO, 한 번에 한 파일)
def _others_allow(job_id: str, my_key: float) -> bool:
    """(락 안에서) 다른 작업이 추출·요약 중이거나, 나보다 먼저 온 대기 작업이 있으면 False."""
    for j in _jobs.values():
        if j["job_id"] == job_id:
            continue
        if j["status"] in EXTRACT_ACTIVE or j["status"] == "running":
            return False
        if j["status"] in ("waiting", "queued") and _order_key(j) < my_key:
            return False
    return True


def _claim_turn(job_id: str, statuses: tuple[str, ...], key_of: Callable[[dict], float],
                on_turn: Callable[[dict], None] | None = None) -> bool:
    """차례가 되면 True. 같은 락 안에서 판정+전환하므로 순서가 꼬이지 않는다.
    동기 호출이 파이프라인을 점유중이거나(_external_active), 이 작업이 statuses 가 아니면 False.
    작업 기록이 없으면(이미 지워짐) 기다릴 이유가 없어 True."""
    with _job_lock:
        if _external_active > 0:
            return False
        job = _jobs.get(job_id)
        if not job:
            return True
        if job["status"] not in statuses:
            return False
        if not _others_allow(job_id, key_of(job)):
            return False
        if on_turn:
            on_turn(job)
        return True


def _start_uploading(job: dict) -> None:
    if job["status"] == "waiting":
        job["status"] = "uploading"
        job["progress"] = {"stage": "uploading"}


def claim_extract_turn(job_id: str) -> bool:
    """추출 차례가 되면 True 를 반환하고 상태를 uploading 으로 바꾼다. 추출 단계가 아니면 False.
    요약 실행중(running)이나 먼저 온 대기·요약 작업이 있어도 False — 추출∥요약 병렬 금지, 전체 FIFO.
    추출은 업로드 도착 시각(created_at)이 순서다."""
    return _claim_turn(job_id, ("uploading", "waiting"), lambda j: j["created_at"], _start_uploading)


def claim_summary_turn(job_id: str) -> bool:
    """요약 차례가 되면 True. 추출중(uploading/extracting)·요약 실행중(running)·
    먼저 온 대기·요약 작업이 있으면 False. 워커가 running 으로 바꾸기 직전에 호출한다.
    요약은 큐 진입 시각이 순서다 (adopt 도 지금 들어온 순서)."""
    return _claim_turn(job_id, ("queued", "running"), _order_key)


def _wait_turn(job_id: str, claim: Callable[[str], bool], what: str) -> None:
    waited = False
    while not claim(job_id):
        if not waited:
            log.info("job %s waiting for %s turn", job_id, what)
            waited = True
        time.sleep(1.0)


def wait_summary_turn(job_id: str) -> None:
    """요약 차례가 올 때까지 대기한다. 추출·선행 요약이 끝나면 풀린다."""
    _wait_turn(job_id, claim_summary_turn, "summary")


def wait_extract_turn(job_id: str) -> None:
    """차례가 올 때까지 대기한다. holder 쪽은 전부 타임아웃이 있는 작업이라
    (변환 180초·AI 호출 타임아웃) 영원히 막히지 않는다."""
    _wait_turn(job_id, claim_extract_turn, "extract")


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


def link_document(job_id: str, document_id: int, file_name: str) -> None:
    """추출 완료: 문서와 연결하고 요약 대기(extracted)로 둔다."""
    _set(job_id, document_id=document_id, file_name=file_name, status="extracted",
         progress={"stage": "extracted"})


def fail_job(job_id: str, error: dict) -> None:
    _set(job_id, status="failed", finished_at=time.time(), error=error)


def adopt(document_id: int, mode: str, llm: str) -> dict | None:
    """추출까지 끝난 작업을 요약 큐에 이어붙인다 (없으면 None → 새로 만든다).
    queued_at 을 지금으로 찍는다 — FIFO는 큐 진입 순서이며, 업로드 시작 시각이 아니다."""
    with _job_lock:
        cands = [j for j in _jobs.values()
                 if j["document_id"] == document_id and j["status"] == "extracted"]
    if not cands:
        return None
    cands.sort(key=lambda j: j["created_at"], reverse=True)
    job = cands[0]
    _set(job["job_id"], mode=mode, llm=llm, status="queued", error=None,
         queued_at=time.time(), progress={"stage": "queued"})
    _pending.put(job["job_id"])
    _ensure_worker()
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
    return _cb


def _ensure_worker() -> None:
    """요약 워커 스레드가 없거나 죽었으면 새로 띄운다 (작업을 만들 때마다 부른다)."""
    global _worker
    with _job_lock:
        if _worker is not None and _worker.is_alive():
            return
        _worker = threading.Thread(target=_worker_loop, daemon=True, name="summary-jobs")
        _worker.start()


def _worker_loop() -> None:
    while True:
        job_id = _pending.get()
        try:
            _run_job(job_id)
        except Exception as e:                      # 예상 못 한 오류가 워커를 죽이지 않게 — 그 작업만 실패로
            log.exception("summary worker error job=%s", job_id)
            _set(job_id, status="failed", finished_at=time.time(), error=InternalError(str(e)).payload()["error"])


def _run_job(job_id: str) -> None:
    wait_summary_turn(job_id)   # 추출·선행 작업이 끝나야 running 으로 (병렬 금지)
    with _job_lock:
        job = _jobs.get(job_id)
    if not job:
        return
    _set(job_id, status="running", started_at=time.time(), progress={"stage": "summarizing"})
    try:
        result = pipeline.run_summary(job["document_id"], job["llm"], job["mode"], job["ai"], config.get(),
                                      on_progress=_progress_cb(job_id))
        _set(job_id, status="done", finished_at=time.time(),
             progress={"stage": "done"}, result=result)
    except Exception as e:  # AppError 는 payload 로, 그 외는 INTERNAL 로
        if not isinstance(e, AppError):
            log.exception("summary job %s failed", job_id)
        err = (e if isinstance(e, AppError) else InternalError(str(e))).payload()["error"]
        _set(job_id, status="failed", finished_at=time.time(), error=err)
