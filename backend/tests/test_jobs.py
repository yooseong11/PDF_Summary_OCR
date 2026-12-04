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


def _put_record(job_id, status, created_at, document_id=1, queued_at=None):
    """워커와 무관하게 레코드만 직접 넣는다 (게이트 판정 단위 테스트용)."""
    from app.services import jobs as jobstore
    with jobstore._job_lock:
        rec = {
            "job_id": job_id, "document_id": document_id, "file_name": "a.pdf",
            "mode": "default", "llm": "local", "status": status, "progress": None,
            "result": None, "error": None, "created_at": created_at,
            "started_at": None, "finished_at": None, "ai": None,
        }
        if queued_at is not None:
            rec["queued_at"] = queued_at
        jobstore._jobs[job_id] = rec


def test_extract_waits_for_running_summary():
    """요약 실행중에는 추출이 차례를 받지 못한다 (한 번에 한 파일)."""
    from app.services import jobs as jobstore
    jobstore.reset()
    try:
        _put_record("s1", "running", 1.0)
        _put_record("e1", "uploading", 2.0, document_id=None)
        assert jobstore.claim_extract_turn("e1") is False
        jobstore._set("s1", status="done", finished_at=3.0)
        assert jobstore.claim_extract_turn("e1") is True
    finally:
        jobstore.reset()


def test_summary_waits_for_extracting_upload():
    """추출중에는 요약이 차례를 받지 못한다 (한 번에 한 파일)."""
    from app.services import jobs as jobstore
    jobstore.reset()
    try:
        _put_record("e1", "extracting", 1.0, document_id=None)
        _put_record("s1", "queued", 2.0)
        assert jobstore.claim_summary_turn("s1") is False
        jobstore._set("e1", status="extracted", document_id=9)
        assert jobstore.claim_summary_turn("s1") is True
    finally:
        jobstore.reset()


def test_pipeline_fifo_by_created_at():
    """먼저 온 작업이 먼저: 늦은 추출은 먼저 온 요약을, 늦은 요약은 먼저 온 대기를 앞지르지 못한다."""
    from app.services import jobs as jobstore
    jobstore.reset()
    try:
        _put_record("s1", "queued", 1.0)
        _put_record("e1", "waiting", 2.0, document_id=None)
        assert jobstore.claim_extract_turn("e1") is False   # 먼저 온 요약이 대기중
        assert jobstore.claim_summary_turn("s1") is True    # 먼저 온 요약은 차례 받음
    finally:
        jobstore.reset()
    jobstore.reset()
    try:
        _put_record("e1", "waiting", 1.0, document_id=None)
        _put_record("s1", "queued", 2.0)
        assert jobstore.claim_summary_turn("s1") is False   # 먼저 온 추출 대기가 있음
        assert jobstore.claim_extract_turn("e1") is True    # 먼저 온 추출은 차례 받음
    finally:
        jobstore.reset()


def test_adopted_job_does_not_deadlock_head():
    """실제 교착 재현: 먼저 큐에 들어간 요약 S 뒤에, 업로드가 먼저 시작된 작업 E 가
    adopt 로 큐에 이어져도 S 는 차례를 받는다 (FIFO는 큐 진입 순)."""
    from app.services import jobs as jobstore
    jobstore.reset()
    try:
        _put_record("s1", "queued", 200.0, queued_at=200.0)   # 워커가 꺼낸 head
        _put_record("e1", "queued", 100.0, queued_at=300.0)   # adopt 로 뒤늦게 큐 진입
        assert jobstore.claim_summary_turn("s1") is True
        # e1 차례가 되면 s1은 이미 진행중이거나 끝났으므로 e1도 막히지 않음
        jobstore._set("s1", status="done", finished_at=400.0)
        assert jobstore.claim_summary_turn("e1") is True
    finally:
        jobstore.reset()


def test_acquire_pipeline_exclusive():
    """동기 호출 점유는 배타적: 점유중에는 다른 진입·추출·요약 차례가 모두 막힌다."""
    from app.services import jobs as jobstore
    jobstore.reset()
    try:
        assert jobstore.acquire_pipeline() is True
        assert jobstore.acquire_pipeline() is False
        _put_record("e1", "uploading", 1.0, document_id=None)
        _put_record("s1", "queued", 2.0)
        assert jobstore.claim_extract_turn("e1") is False
        assert jobstore.claim_summary_turn("s1") is False
        jobstore.release_pipeline()
        jobstore._set("e1", status="done", finished_at=3.0)
        jobstore._set("s1", status="done", finished_at=3.0)
        assert jobstore.acquire_pipeline() is True
        jobstore.release_pipeline()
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
