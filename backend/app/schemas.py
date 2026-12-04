"""API 요청/응답 형식 (요구사항 정의서 IF-01 ~ IF-06)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class UploadResponse(BaseModel):                 # IF-01
    document_id: int
    file_name: str
    page_count: int
    ocr_used: bool
    ocr_pages: list[int] = Field(default_factory=list, description="OCR 로 읽은 페이지 번호")
    extract_s: float


SummaryMode = Literal["default", "sections"]


class SummaryRequest(BaseModel):                 # IF-02
    llm: Literal["local", "ollama"] = "local"   # 로컬 모델만 (v0.16 ChatGPT 제거). ollama 는 local 의 별칭(요구사항 정의서 표기 호환)
    mode: SummaryMode = Field("default", description="default: 전체 요약 1개 (기존) · sections: 내용 구간별 요약 + 전체 요약")


class KeyPoint(BaseModel):
    title: str
    description: str


class SummarySection(BaseModel):
    """구간별 요약 1개 (mode=sections). 쪽 범위는 원문 기준."""
    title: str
    page_from: int
    page_to: int
    summary: str
    key_points: list[str]


class Summary(BaseModel):
    overview: str
    key_points: list[KeyPoint]
    conclusion: str
    mode: SummaryMode = "default"
    sections: list[SummarySection] = Field(default_factory=list, description="구간별 요약 (sections 모드에서 나눌 수 없으면 빈 목록)")


class Keyword(BaseModel):
    word: str
    category: str
    pages: list[int]


class SummaryResponse(BaseModel):
    document_id: int
    summary: Summary
    keywords: list[Keyword]
    llm: str
    llm_model: str
    elapsed_s: float


class OcrBlock(BaseModel):
    """쪽 안의 블록 1개 (텍스트 레이어 구조 분석 또는 OCR 레이아웃). bbox 는 쪽 기준 0~1000."""
    type: str                                # title | text | table | image | chart | caption …
    text: str = ""                           # 표는 마크다운
    bbox: list[int] | None = None
    rescued: bool = False                    # 그림 읽기 모델(Surya)이 읽은 블록 — 화면 '그림 판독' 표시 (수치 확인 권장)


class PageText(BaseModel):
    page_no: int
    text: str                                # 블록을 '[종류] 내용' 으로 이은 요약·검색용 텍스트
    source: Literal["text_layer", "ocr"]
    blocks: list[OcrBlock] | None = None     # 없으면 None (빈 쪽, 레이아웃 표시가 없는 OCR, v0.13 이전 문서)


class DocumentInfo(BaseModel):
    document_id: int
    file_name: str
    file_size: int
    file_type: str
    page_count: int
    ocr_used: bool
    ocr_model: str | None
    created_at: str


class DocumentDetail(DocumentInfo):              # IF-04
    text: str
    pages: list[PageText]
    summary: Summary | None                      # 요청한 방식(?mode=)의 결과, 없으면 가장 최근 결과
    modes: list[SummaryMode] = []                # 이 문서에 저장된 요약 방식들 (v0.22: 방식마다 따로 보관)
    keywords: list[Keyword]
    llm: str | None
    llm_model: str | None
    # 유사 검색 색인 상태 (문서 단위) — 문서 화면에서 다시 색인할 수 있게
    index_status: Literal["ok", "failed", "pending", "missing"] | None = None
    index_error: str | None = None


class ListItem(BaseModel):                       # 행 = 요약 결과 (문서 × 요약 방식), 요약 전 문서는 mode=None 한 행
    document_id: int
    file_name: str
    created_at: str                              # 업로드 시각
    page_count: int
    keywords: list[str]
    summarized: bool
    mode: SummaryMode | None = None              # 이 행의 요약 방식
    summarized_at: str | None = None             # 이 결과를 만든 시각
    result_count: int = 0                        # 이 문서에 저장된 요약 결과 수 (삭제 안내용: 1이면 파일까지 지워짐)
    doc_modes: list[SummaryMode] = []            # 이 문서(업로드)에 저장된 요약 방식들 — 삭제하면 무엇이 남는지 안내
    # 유사 검색 색인 상태 (v0.26): ok | failed | pending(색인 중) | missing(요약됐지만 색인 없음) | None(요약 전)
    index_status: Literal["ok", "failed", "pending", "missing"] | None = None
    index_error: str | None = None               # failed 일 때 화면용 이유


class DeleteResponse(BaseModel):                 # 결과 삭제
    document_id: int
    mode: SummaryMode | None
    document_deleted: bool                       # 마지막 결과(또는 문서 전체)를 지워 업로드 파일·원문·색인까지 지웠는지


class ListResponse(BaseModel):                   # IF-03
    items: list[ListItem]
    total: int
    page: int
    page_size: int


class JobCreate(BaseModel):                      # 요약 작업 등록
    document_id: int
    mode: SummaryMode = "default"
    llm: Literal["local", "ollama"] = "local"


class JobInfo(BaseModel):
    job_id: str
    document_id: int | None = None       # 추출 전(업로드·추출중)에는 아직 없음
    file_name: str
    mode: SummaryMode = "default"
    llm: str = "local"
    status: Literal["uploading", "extracting", "waiting", "extracted", "queued", "running", "done", "failed"] = "queued"
    progress: dict | None = None
    result: SummaryResponse | None = None
    error: dict | None = None
    created_at: float = 0
    started_at: float | None = None
    finished_at: float | None = None


class JobListResponse(BaseModel):
    items: list[JobInfo]
    total_active: int


class SimilarItem(BaseModel):
    document_id: int
    file_name: str
    created_at: str
    keywords: list[str]
    score: float


class SimilarResponse(BaseModel):                # IF-06
    items: list[SimilarItem]
    indexed_documents: int
    summarized_documents: int = 0                # 요약된 문서 수 — indexed 보다 많으면 일부가 검색 대상에서 빠진 것 (v0.26)
    failed_documents: int = 0                    # 그중 색인 실패로 빠진 문서 수


class AskTurn(BaseModel):                        # 이전 대화 한 턴 (화면이 들고 있다가 같이 보냄 — 서버는 저장하지 않음)
    q: str = Field(max_length=500)
    a: str = Field(max_length=6000)


class AskRequest(BaseModel):                     # 문서 질문하기
    question: str = Field(min_length=1, max_length=500)
    history: list[AskTurn] = Field(default_factory=list, max_length=10)


class AskCitation(BaseModel):
    page_no: int
    block_index: int | None = None               # 그 쪽 blocks 배열 안의 순서 (원문 블록으로 이동). 없으면 쪽까지만
    excerpt: str


class AskResponse(BaseModel):
    answer: str
    citations: list[AskCitation]
    mode: Literal["full", "retrieved", "partial"]   # 전문 / 검색한 조각 / 색인 없이 앞부분만
    note: str | None = None
    model: str = ""


class ReindexFailure(BaseModel):
    document_id: int
    error: str


class ReindexResponse(BaseModel):                # 다시 색인 (v0.26)
    indexed: int
    failed: list[ReindexFailure]
    model: str
