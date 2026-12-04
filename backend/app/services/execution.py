"""작업의 계산을 격리한다. 종료된 계산은 부모의 파일·DB를 변경할 수 없다."""
from __future__ import annotations

import multiprocessing
import os
import signal
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

from .. import config
from ..errors import AppError, InternalError, TaskCancelled, TaskTimeout, TaskInterrupted, from_payload

_local = threading.local()


@dataclass
class Control:
    timeout_s: float
    cancelled: threading.Event = field(default_factory=threading.Event)
    deadline: float | None = None
    interrupted: bool = False

    def check(self):
        if self.cancelled.is_set():
            raise TaskInterrupted() if self.interrupted else TaskCancelled()
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise TaskTimeout()


@contextmanager
def scope(control):
    previous = getattr(_local, "control", None)
    _local.control = control
    if control.deadline is None:
        control.deadline = time.monotonic() + control.timeout_s
    try:
        control.check()
        yield
    finally:
        _local.control = previous


def current():
    return getattr(_local, "control", None)


def check():
    control = current()
    if control is not None:
        control.check()


def _child(conn, operation, cfg, ai, args, parent_pid):
    # 모델·변환 자식도 같은 프로세스 그룹으로 종료한다.
    if os.name == "posix":
        os.setsid()
    def watch_parent():
        while True:
            time.sleep(0.5)
            if os.getppid() != parent_pid:
                if os.name == "posix":
                    os.killpg(os.getpid(), signal.SIGKILL)
                os._exit(1)
    threading.Thread(target=watch_parent, daemon=True).start()
    from .ai import create
    model = ai if ai is not None else create(cfg)
    def send_state():
        if ai is not None:
            conn.send(("state", vars(model)))
    try:
        def progress(ev):
            conn.send(("progress", ev))
        if operation == "extract":
            from . import extract
            data, kind, image_ocr = args
            result = extract.extract(data, kind, model, cfg, image_ocr=image_ocr, on_progress=progress)
        elif operation == "summary":
            from . import summarize
            pages, llm, mode = args
            result = summarize.summarize(pages, llm, model, cfg, mode=mode, on_progress=progress)
        elif operation == "index":
            from .search import embed_all
            result = embed_all(args[0], model)
        elif operation == "embed":
            result = model.embed(*args)
        elif operation == "ask":
            from .ask import generate_answer
            result = generate_answer(model, *args, on_text=lambda t: progress({"delta": t}))
        else:
            raise ValueError(operation)
        send_state()
        conn.send(("result", result))
    except AppError as exc:
        send_state()
        conn.send(("error", (exc.status, exc.payload()["error"])))
    except BaseException as exc:
        send_state()
        conn.send(("error", (500, InternalError(str(exc)).payload()["error"])))
    finally:
        try:
            model.shutdown()
        finally:
            conn.close()


def _stop(process):
    if process.pid is None:
        return
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            if process.is_alive():
                process.kill()
    elif process.is_alive():
        import subprocess
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, timeout=10)
        if process.is_alive():
            process.kill()
    process.join(timeout=5)
    if process.is_alive():
        process.kill()
        process.join(timeout=5)
    process.close()


def compute(operation, cfg, ai, args, on_progress):
    """워커 밖의 단위 호출은 기존 경로를 쓰고, 워커에서는 취소 가능한 계산을 실행한다."""
    control = current()
    if control is None:
        if operation == "extract":
            from . import extract
            data, kind, image_ocr = args
            return extract.extract(data, kind, ai, cfg, image_ocr=image_ocr, on_progress=on_progress)
        if operation == "summary":
            from . import summarize
            pages, llm, mode = args
            return summarize.summarize(pages, llm, ai, cfg, mode=mode, on_progress=on_progress)
        if operation == "index":
            from .search import embed_all
            return embed_all(args[0], ai)
        if operation == "ask":
            from .ask import generate_answer
            return generate_answer(ai, *args, on_text=(lambda t: on_progress({"delta": t})) if on_progress else None)
        return ai.embed(*args)
    control.check()
    ctx = multiprocessing.get_context("spawn")
    receive, send = ctx.Pipe(duplex=False)
    # LocalAI에는 스레드 락이 있다. 자식 안에서 같은 설정으로 새로 만든다.
    from .ai import LocalAI
    child_ai = None if isinstance(ai, LocalAI) else ai
    process = ctx.Process(target=_child, args=(send, operation, cfg, child_ai, args, os.getpid()), daemon=False)
    try:
        process.start()
        send.close()
        while True:
            control.check()
            if receive.poll(0.1):
                try:
                    kind, value = receive.recv()
                except EOFError as exc:
                    raise InternalError("계산 프로세스가 결과 없이 종료되었습니다.") from exc
                if kind == "state":
                    if ai is not None:
                        vars(ai).update(value)
                elif kind == "progress":
                    if on_progress:
                        on_progress(value)
                elif kind == "error":
                    status, payload = value
                    error = from_payload(payload)
                    error.status = status
                    raise error
                else:
                    control.check()
                    return value
            elif not process.is_alive():
                raise InternalError("계산 프로세스가 비정상 종료되었습니다.")
    finally:
        receive.close()
        send.close()
        _stop(process)
