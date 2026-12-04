"""공통 오류 (FR-15). 응답 형식: {"error": {"code", "msg_id", "message", "detail"}}

msg_id 는 화면 정의서의 메시지 ID 이며, 프론트엔드가 한 곳에서 사용자 메시지로 바꾼다.
"""
from __future__ import annotations


class AppError(Exception):
    status = 400
    code = "BAD_REQUEST"
    msg_id: str | None = None
    message = "요청을 처리할 수 없습니다."

    def __init__(self, detail: str = "", *, message: str | None = None):
        super().__init__(detail or self.message)
        self.detail = detail
        if message:
            self.message = message

    def payload(self) -> dict:
        return {"error": {"code": self.code, "msg_id": self.msg_id, "message": self.message, "detail": self.detail}}


class InvalidFileType(AppError):
    status, code, msg_id = 415, "INVALID_FILE_TYPE", "MSG-01"
    message = "지원하지 않는 파일 형식입니다. PDF·이미지·HWP·Office 파일만 업로드할 수 있습니다."


class FileTooLarge(AppError):
    status, code, msg_id = 413, "FILE_TOO_LARGE", "MSG-02"
    message = "파일 크기는 20MB 이하여야 합니다."


class TooManyPages(AppError):
    """쪽수 상한 초과 — 일부만 처리해 결과가 빠지지 않도록 거절한다 (DF-02). 문구에 실제 쪽수를 넣으므로 msg_id 없음."""
    status, code, msg_id = 413, "TOO_MANY_PAGES", None

    def __init__(self, pages: int, limit: int):
        super().__init__(f"{pages}쪽 > {limit}쪽",
                         message=f"문서가 너무 깁니다 ({pages}쪽). {limit}쪽 이하 문서만 처리할 수 있습니다.")


class ExtractFailed(AppError):
    status, code, msg_id = 422, "EXTRACT_FAILED", "MSG-03"
    message = "문서에서 텍스트를 읽지 못했습니다. 다른 파일로 시도해 주세요."


class AIFailed(AppError):
    status, code, msg_id = 502, "AI_FAILED", "MSG-04"
    message = "요약에 실패했습니다. 다시 시도하거나 다른 모델을 선택해 주세요."


class IndexFailed(AppError):
    """유사 검색용 임베딩 색인 실패 (v0.26) — 요약 실패(MSG-04)와 구분한다."""
    status, code, msg_id = 502, "INDEX_FAILED", None
    message = "유사 검색용 색인을 만들지 못했습니다."


class AITimeout(AIFailed):
    status, code = 504, "AI_TIMEOUT"


class AIUnavailable(AIFailed):
    status, code = 503, "AI_UNAVAILABLE"


class NotFound(AppError):
    status, code = 404, "NOT_FOUND"
    message = "문서를 찾을 수 없습니다."


class DBError(AppError):
    status, code, msg_id = 503, "DB_UNAVAILABLE", "MSG-05"
    message = "서버에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요."


class SummaryNotReady(AppError):
    """요약하지 않은 문서의 결과(다운로드 등)를 요청했을 때."""
    status, code = 400, "SUMMARY_NOT_READY"
    message = "아직 요약하지 않은 문서입니다."


class InvalidRequest(AppError):
    """요청 형식 검증 실패 (FastAPI RequestValidationError 를 같은 응답 형식으로)."""
    status, code = 422, "VALIDATION"
    message = "요청 형식이 올바르지 않습니다."

    def __init__(self, detail: str = ""):
        super().__init__(detail[:500])


class InternalError(AppError):
    """처리하지 못한 예외 — 응답 형식을 한 곳에서 만든다 (라우터·작업 큐·500 핸들러가 같이 씀)."""
    status, code = 500, "INTERNAL"
    message = "서버 내부 오류가 발생했습니다."

    def __init__(self, detail: str = ""):
        super().__init__(detail[:300])


class TaskCancelled(AppError):
    status, code = 409, "TASK_CANCELLED"
    message = "연결이 종료되어 작업을 취소했습니다."


class TaskTimeout(AppError):
    status, code = 504, "TASK_TIMEOUT"
    message = "작업 제한 시간을 초과했습니다. 다시 시도해 주세요."


class TaskInterrupted(AppError):
    status, code = 409, "TASK_INTERRUPTED"
    message = "서버 중단으로 작업이 완료되지 않았습니다. 다시 시도해 주세요."


class DocumentBusy(AppError):
    status, code = 409, "DOCUMENT_BUSY"
    message = "처리 중인 문서는 작업이 끝난 뒤 삭제할 수 있습니다."


def from_payload(payload: dict) -> AppError:
    """저장·프로세스 경계에서 공통 오류를 원래 HTTP 상태와 함께 복원한다."""
    classes = [AppError]
    error_class = AppError
    status = 500
    while classes:
        cls = classes.pop()
        if cls.code == payload["code"]:
            error_class, status = cls, cls.status
            break
        classes.extend(cls.__subclasses__())
    error = error_class.__new__(error_class)
    AppError.__init__(error, payload.get("detail", ""), message=payload["message"])
    error.code, error.msg_id, error.status = payload["code"], payload.get("msg_id"), status
    return error
