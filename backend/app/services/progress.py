"""Short-lived, request-scoped progress for the local processing server.

진행 상태는 이 프로세스 메모리에만 있다. uvicorn 워커를 여러 개 띄우면 조회가 다른 워커로 갈 수 있어 동작하지 않는다.
작업이 끝나면 라우터가 clear()로 지운다. TTL 정리는 요청이 중간에 죽어 clear()가 불리지 않은 경우를 위한 안전장치다.
"""
from threading import Lock
from time import monotonic
from typing import Callable

_lock = Lock()
_jobs: dict[str, tuple[float, dict]] = {}
_TTL = 3600


def _sweep(now: float) -> None:
    for key in [k for k, (t, _) in _jobs.items() if now - t > _TTL]:
        del _jobs[key]


def reporter(job_id: str | None) -> Callable[..., None]:
    def report(**state):
        if job_id is None:
            return
        now = monotonic()
        with _lock:
            if job_id not in _jobs:                # 오래된 항목 정리는 새 작업이 등록될 때만 한다
                _sweep(now)
            _jobs[job_id] = (now, state)
    return report


def clear(job_id: str | None) -> None:
    if job_id is None:
        return
    with _lock:
        _jobs.pop(job_id, None)


def get(job_id: str) -> dict:
    with _lock:
        entry = _jobs.get(job_id)
        return dict(entry[1]) if entry and monotonic() - entry[0] <= _TTL else {}
