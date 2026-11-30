"""Short-lived, request-scoped progress for the local processing server.

진행 상태는 이 프로세스 메모리에만 있다. uvicorn 워커를 여러 개 띄우면 조회가 다른 워커로 갈 수 있어 동작하지 않는다.
"""
from threading import Lock
from time import monotonic
from typing import Callable

_lock = Lock()
_jobs: dict[str, tuple[float, dict]] = {}
_TTL = 3600


def reporter(job_id: str | None) -> Callable[..., None]:
    def report(**state):
        if job_id is None:
            return
        now = monotonic()
        with _lock:
            for key in list(_jobs):
                if now - _jobs[key][0] > _TTL:
                    del _jobs[key]
            _jobs[job_id] = (now, state)
    return report


def get(job_id: str) -> dict:
    with _lock:
        entry = _jobs.get(job_id)
        return dict(entry[1]) if entry and monotonic() - entry[0] <= _TTL else {}
