"""작업 상태 이력. 계산 입력·AI 객체 없이 공개 상태만 원자적으로 저장한다."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from ..schemas import JobInfo


class JobHistory:
    def __init__(self, path: Path):
        self.path = path

    def read(self) -> list[dict]:
        if not self.path.exists():
            return []
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("jobs"), list):
            raise ValueError("작업 이력 형식이 올바르지 않습니다.")
        jobs = [JobInfo.model_validate(job).model_dump() for job in data["jobs"]]
        if len({job["job_id"] for job in jobs}) != len(jobs):
            raise ValueError("작업 이력에 중복 ID가 있습니다.")
        return jobs

    def write(self, jobs: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             prefix=".jobs-", suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                json.dump({"version": 1, "jobs": jobs}, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
