"""요약 작업 큐 + WS 테스트 (WCS 대기열·이어보기 기반)."""
from __future__ import annotations

import time

from conftest import upload


def _wait_done(client, job_id, timeout=30):
    for _ in range(int(timeout * 2)):
        j = client.get(f"/api/jobs/{job_id}").json()
        if j["status"] in ("done", "failed"):
            return j
        time.sleep(0.5)
    raise AssertionError(f"job {job_id} not finished")


def test_upload_progress_flips_status_to_extracting():
    """진행 이벤트가 오면 uploading → extracting 으로 넘어간다 (알약에 변환중 등이 뜨는 조건)."""
    from app.services import jobs as jobstore
    jobstore.reset()
    try:
        created = jobstore.create_upload_job("r.pdf", ai=None)
        assert created["status"] == "uploading"
        jobstore.update_progress(created["job_id"], {"stage": "extracting", "step": "convert"})
        got = jobstore.get_job(created["job_id"])
        assert got["status"] == "extracting", got
        assert got["progress"]["step"] == "convert", got
    finally:
        jobstore.reset()


def test_job_lifecycle(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    r = client.post("/api/jobs", json={"document_id": doc})
    assert r.status_code == 200, r.text
    job_id = r.json()["job_id"]
    assert r.json()["status"] in ("queued", "running", "done")
    j = _wait_done(client, job_id)
    assert j["status"] == "done", j
    assert j["result"]["summary"]["overview"]
    # 완료 후 IF-04 상세와 같은 요약이 저장됨
    detail = client.get(f"/api/documents/{doc}").json()
    assert detail["summary"]["overview"] == j["result"]["summary"]["overview"]


def test_job_list_and_active_for_document(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    r = client.post("/api/jobs", json={"document_id": doc, "mode": "sections"})
    assert r.status_code == 200, r.text
    lst = client.get("/api/jobs").json()
    assert lst["total_active"] >= 0
    assert any(i["job_id"] == r.json()["job_id"] for i in lst["items"])
    act = client.get(f"/api/documents/{doc}/active-job").json()
    assert act is None or act["document_id"] == doc  # 끝나면 None, 진행중이면 해당 문서
    _wait_done(client, r.json()["job_id"])
    assert client.get(f"/api/documents/{doc}/active-job").json() is None


def test_job_404(client):
    assert client.post("/api/jobs", json={"document_id": 999999}).status_code == 404
    assert client.get("/api/jobs/nonexistent").status_code == 404
    assert client.get("/api/jobs/nonexistent/draft-tail").status_code == 404


def test_draft_tail_returns_only_new_text():
    """꼬리 API: since 이후 글자만 + 전체 길이. 범위 밖이면 처음부터."""
    from app.services import jobs as jobstore
    jobstore.reset()
    try:
        jid = jobstore.create_upload_job("r.pdf", ai=None)["job_id"]
        from app.routers.jobs import job_draft_tail
        assert job_draft_tail(jid) == {"text": "", "len": 0, "done": False}
        cb = jobstore._progress_cb(jid)
        cb({"step": "final", "page": 0, "pages": 0, "delta": '{"overview": "가'})
        cb({"step": "final", "page": 0, "pages": 0, "delta": '나"'})
        got = job_draft_tail(jid, since=0)
        assert got == {"text": '{"overview": "가나"', "len": 17, "done": False}
        assert job_draft_tail(jid, since=17) == {"text": "", "len": 17, "done": False}
        assert job_draft_tail(jid, since=5) == {"text": 'rview": "가나"', "len": 17, "done": False}
        cb({"step": "final", "page": 0, "pages": 0})            # 재시작 → 비움
        full = job_draft_tail(jid, since=17)                    # 범위 밖 → 처음부터(빈 글)
        assert full == {"text": "", "len": 0, "done": False}
        jobstore._set(jid, status="done")
        assert job_draft_tail(jid)["done"] is True
    finally:
        jobstore.reset()


def test_one_at_a_time_in_fifo_order():
    """한 번에 한 일만, 들어온 순서대로 돈다 (추출·요약·동기 호출이 같은 큐)."""
    import threading
    from app.services import jobs as jobstore
    jobstore.reset()
    try:
        order, running, overlap = [], [0], []
        gate = threading.Event()

        def task(name, wait=None):
            def fn():
                running[0] += 1
                overlap.append(running[0])
                if wait:
                    wait.wait(5)
                order.append(name)
                running[0] -= 1
                return name
            return fn
        f1 = jobstore.submit(task("a", gate))
        f2 = jobstore.submit(task("b"))
        f3 = jobstore.submit(task("c"))
        assert not f2.done()                      # a 가 끝나기 전에는 b 가 시작하지 않는다
        gate.set()
        assert [f.result(5) for f in (f1, f2, f3)] == ["a", "b", "c"]
        assert order == ["a", "b", "c"] and max(overlap) == 1
    finally:
        jobstore.reset()


def test_run_exclusive_returns_result_and_raises_error():
    from app.services import jobs as jobstore
    jobstore.reset()
    try:
        assert jobstore.run_exclusive(lambda: 7) == 7
        try:
            jobstore.run_exclusive(lambda: (_ for _ in ()).throw(ValueError("x")))
            raise AssertionError("예외가 올라와야 함")
        except ValueError:
            pass
        assert jobstore.run_exclusive(lambda: 8) == 8         # 예외 뒤에도 워커가 산다
    finally:
        jobstore.reset()


def test_extract_job_waits_then_becomes_uploading():
    """앞선 일이 있으면 waiting, 워커가 시작하면 uploading, 진행 이벤트가 오면 extracting."""
    import threading
    from app.services import jobs as jobstore
    jobstore.reset()
    try:
        gate = threading.Event()
        blocker = jobstore.submit(lambda: gate.wait(5))
        job = jobstore.create_upload_job("r.pdf", ai=None)
        assert job["status"] == "waiting"
        seen = []
        result = []
        t = threading.Thread(target=lambda: result.append(jobstore.run_extract(
            job["job_id"], lambda: seen.append(jobstore.get_job(job["job_id"])["status"]) or "ok")))
        t.start()
        assert jobstore.get_job(job["job_id"])["status"] == "waiting"
        gate.set()
        t.join(5)
        blocker.result(5)
        assert result == ["ok"] and seen == ["uploading"]
    finally:
        jobstore.reset()


def test_failed_extract_keeps_its_own_error():
    """추출이 AppError 로 실패해 작업을 failed 로 표시했다면, 워커가 INTERNAL 로 덮어쓰지 않는다."""
    from app.errors import ExtractFailed
    from app.services import jobs as jobstore
    jobstore.reset()
    try:
        job = jobstore.create_upload_job("r.pdf", ai=None)

        def fn():
            e = ExtractFailed("글자 없음")
            jobstore.fail_job(job["job_id"], e.payload()["error"])
            raise e
        try:
            jobstore.run_extract(job["job_id"], fn)
            raise AssertionError("예외가 올라와야 함")
        except ExtractFailed:
            pass
        got = jobstore.get_job(job["job_id"])
        assert got["status"] == "failed" and got["error"]["code"] == "EXTRACT_FAILED"
    finally:
        jobstore.reset()


def test_upload_registers_tracking_job_and_adopt_summarizes(client, digital_pdf):
    """IF-01 시작 시 추적 작업이 생기고(extracted 연결), 요약 요청은 그 작업을 이어받는다."""
    up = upload(client, digital_pdf, "r.pdf").json()
    doc = up["document_id"]
    items = client.get("/api/jobs").json()["items"]
    tracked = [j for j in items if j["document_id"] == doc]
    assert tracked and tracked[0]["status"] == "extracted", tracked
    r = client.post("/api/jobs", json={"document_id": doc})
    assert r.status_code == 200, r.text
    assert r.json()["job_id"] == tracked[0]["job_id"]       # 새로 만들지 않고 이어받음
    j = _wait_done(client, r.json()["job_id"])
    assert j["status"] == "done" and j["result"]["summary"]["overview"], j


def test_jobs_poll_sees_created_job(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    created = client.post("/api/jobs", json={"document_id": doc}).json()
    assert created["job_id"]
    lst = client.get("/api/jobs").json()
    assert any(i["job_id"] == created["job_id"] for i in lst["items"])
    _wait_done(client, created["job_id"])


def test_jobs_ws_snapshot(client, digital_pdf):
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    created = client.post("/api/jobs", json={"document_id": doc}).json()
    with client.websocket_connect("/api/ws/jobs") as ws:
        ws.send_text('{"watch": "all"}')
        got = None
        for _ in range(20):
            msg = ws.receive_text()
            import json as _json
            data = _json.loads(msg)
            if any(j["job_id"] == created["job_id"] for j in data["jobs"]):
                got = data
                break
        assert got is not None, "WS 스냅샷에 등록한 작업이 보여야 함"
    _wait_done(client, created["job_id"])


def test_summary_progress_and_draft_in_job():
    """sud-ws × main 병합 (D24): 요약 진행은 IF-02 ?stream=1 과 같은 형식으로 작업에 기록되고,
    최종 단계 조각(delta)은 progress.draft 에 쌓였다가 다시 시도(delta 없는 final)하면 비워진다."""
    from app.services import jobs as jobstore
    jobstore.reset()
    try:
        jid = jobstore.create_upload_job("r.pdf", ai=None)["job_id"]
        cb = jobstore._progress_cb(jid)
        cb({"step": "section", "page": 2, "pages": 5, "title": "시스템 구성"})
        p = jobstore.get_job(jid)["progress"]
        assert p == {"stage": "summarizing", "step": "section", "page": 2, "pages": 5, "title": "시스템 구성"}
        cb({"step": "final", "page": 0, "pages": 0})                       # 시도 시작
        cb({"step": "final", "page": 0, "pages": 0, "delta": '{"overview": "가'})
        cb({"step": "final", "page": 0, "pages": 0, "delta": '나"'})
        assert jobstore.get_job(jid)["progress"]["draft"] == '{"overview": "가나"'
        cb({"step": "final", "page": 0, "pages": 0})                       # JSON 이 깨져 다시 시도 → 비움
        assert jobstore.get_job(jid)["progress"]["draft"] == ""
    finally:
        jobstore.reset()


def test_job_records_main_style_progress(client, digital_pdf, monkeypatch):
    """작업 워커가 summarize() 진행(note·section·final + delta)을 받아 끝까지 돌고, 마지막 draft 에 요약 글이 쌓인다."""
    from app.services import jobs as jobstore
    seen = []
    orig = jobstore._progress_cb

    def spy(job_id):
        cb = orig(job_id)

        def wrapped(p):
            cb(p)
            seen.append(dict(jobstore.get_job(job_id)["progress"]))
        return wrapped
    monkeypatch.setattr(jobstore, "_progress_cb", spy)
    doc = upload(client, digital_pdf, "r.pdf").json()["document_id"]
    j = _wait_done(client, client.post("/api/jobs", json={"document_id": doc}).json()["job_id"])
    assert j["status"] == "done", j
    finals = [p for p in seen if p.get("step") == "final"]
    assert finals and finals[-1]["draft"].lstrip().startswith("{") and "overview" in finals[-1]["draft"]


def test_concurrent_uploads_and_summary_run_one_at_a_time(client, digital_pdf, monkeypatch):
    """업로드 2건과 요약 1건이 동시에 들어와도 한 번에 하나만 돈다 (추출·요약이 같은 워커)."""
    import threading
    from app.services import documents as docs_service, pipeline
    doc = upload(client, digital_pdf, "first.pdf").json()["document_id"]

    lock, running, peak, order = threading.Lock(), [0], [0], []
    real_upload, real_summary = docs_service.run_upload, pipeline.run_summary

    def watch(name, real):
        def wrapped(*a, **k):
            with lock:
                running[0] += 1
                peak[0] = max(peak[0], running[0])
                order.append(f"{name}+")
            try:
                time.sleep(0.3)
                return real(*a, **k)
            finally:
                with lock:
                    running[0] -= 1
        return wrapped
    monkeypatch.setattr(docs_service, "run_upload", watch("upload", real_upload))
    monkeypatch.setattr(pipeline, "run_summary", watch("summary", real_summary))

    statuses = []
    ts = [threading.Thread(target=lambda n=n: statuses.append(upload(client, digital_pdf, n).status_code))
          for n in ("a.pdf", "b.pdf")]
    [t.start() for t in ts]
    time.sleep(0.1)
    job_id = client.post("/api/jobs", json={"document_id": doc}).json()["job_id"]
    [t.join(30) for t in ts]
    assert statuses == [200, 200]
    assert _wait_done(client, job_id)["status"] == "done"
    assert peak[0] == 1, f"겹쳐 실행됨: {order}"
    assert sorted(order) == ["summary+", "upload+", "upload+"]


def test_ws_pushes_on_change_and_stays_idle_otherwise(client, monkeypatch):
    """WS 는 변화가 있을 때만 보낸다: 가만히 있으면 서버가 스냅샷을 만들지 않고, 작업이 생기면 바로 온다."""
    import json as _json
    import threading
    from app.services import jobs as jobstore
    calls = [0]
    real = jobstore.list_jobs

    def counting(*a, **k):
        calls[0] += 1
        return real(*a, **k)
    monkeypatch.setattr(jobstore, "list_jobs", counting)
    with client.websocket_connect("/api/ws/jobs") as ws:
        _json.loads(ws.receive_text())                       # 연결 직후 현재 스냅샷
        ws.send_text('{"watch": "all"}')
        time.sleep(0.6)                                      # watch 로 한 번 다시 계산한 것까지 가라앉힘
        base = calls[0]
        time.sleep(1.5)                                      # 예전 방식이면 0.5초마다 3번쯤 계산했다
        assert calls[0] == base, f"변화가 없는데 스냅샷을 만듦: {calls[0] - base}번"
        got = []
        t = threading.Thread(target=lambda: got.append(_json.loads(ws.receive_text())))
        t.start()
        t0 = time.time()
        jobstore.create_upload_job("pushed.pdf", ai=None)
        t.join(5)
        assert got and any(j["file_name"] == "pushed.pdf" for j in got[0]["jobs"]), "변경이 전송되지 않음"
        assert time.time() - t0 < 1.0, "알림 후 1초 안에 와야 함"
    jobstore.reset()
