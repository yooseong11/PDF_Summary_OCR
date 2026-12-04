"""설정의 타입 있는 뷰 — 기본값은 이 파일 한 곳에만 둔다.

config.yaml 을 읽은 dict(config.get()) 가 그대로 흘러다니고, 코드 곳곳이 `cfg.get("x", {}).get("y", 기본값)` 으로
읽던 것을 `config.settings(cfg).x.y` 로 바꾸기 위한 모델이다. 함수 시그니처는 그대로 cfg: dict 를 받는다
(테스트가 {} 나 일부 항목만 있는 dict 를 넘겨도 같은 기본값이 나오게).

- 값이 없으면 여기 기본값. 섹션이 비어 있거나 null 이어도 된다 (예전 `or {}` 와 같음).
- 숫자 문자열("20")은 숫자로, 숫자는 문자열 항목(key_points: 5)에 문자열로 바꿔 받는다.
- 모르는 키는 지우지 않고 보존한다 (extra="allow"). 특히 ai 의 모델 정의(ocr·llm·figure·embedding·llamacpp)는
  model_bench 에 통째로 넘기는 구조라 타입을 붙이지 않고 dict 그대로 둔다 (LocalAI 가 읽음).
- 기본값은 예전에 코드에 흩어져 있던 값과 같다. config.yaml 은 그 위에서 일부를 덮어쓴다 (tests/test_settings.py 가 대조).
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Section(BaseModel):
    model_config = ConfigDict(extra="allow", coerce_numbers_to_str=True)

    @model_validator(mode="before")
    @classmethod
    def _null_is_empty(cls, v):
        return {} if v is None else v


class ServerSettings(_Section):
    host: str = "127.0.0.1"
    port: int = 8000
    cors_origins: list[str] = ["*"]
    https: bool = False
    certfile: str | None = ""
    keyfile: str | None = ""


class DatabaseSettings(_Section):
    url: str | None = None                      # 비밀번호가 들어가므로 보통 .env 의 DATABASE_URL (config.database_url)


class StorageSettings(_Section):
    data_dir: str = "data"
    log_dir: str = "logs"


class UploadSettings(_Section):
    max_mb: int | float = 20
    allowed_exts: list[str] | None = None       # None = 지원하는 확장자 전부 (extract.inputs.validation.SIGNATURES)


class ImageOcrSettings(_Section):
    """글자가 있는 쪽 안의 그림(그래프·캡처)만 영역 OCR — PDF 구조 분석, 모델 불필요."""
    enabled: bool = True
    min_area_ratio: float = 0.02                # 쪽 넓이 대비 (2% 미만 이미지는 로고·아이콘으로 제외)
    min_side_pt: float = 40                     # 짧은 변 최소 (pt)
    repeat_pages: int = 3                       # 이만큼 이상 쪽에 나오는 같은 이미지는 머리말·로고로 제외
    covered_chars: int = 20                     # 이미지 영역 안에 이미 이만큼 글자가 있으면 제외
    max_regions_per_page: int = 8


class FigureFillSettings(_Section):
    """OCR 결과에서 내용이 빈 그림 블록을 잘라 ai.figure(Surya)로 한 번씩 읽어 채움."""
    enabled: bool = True
    min_area_ratio: float = 0.03                # 쪽의 3% 미만 그림 블록은 제외
    max_per_page: int = 8
    crop_dpi: int = 300
    crop_pad: float = 0.02                      # 조각 둘레 여백 (쪽 크기 대비)
    uncovered_ink_ratio: float = 0.25           # OCR 블록 밖 잉크가 이 비율 이상이면 쪽 전체를 그림 읽기로 한 번 더


class ExtractSettings(_Section):
    min_text_chars: int = 20                    # 텍스트 레이어가 이보다 짧으면 스캔 쪽으로 보고 OCR
    render_dpi: int = 150
    max_side: int = 1600
    broken_text_ratio: float = 0.1              # 깨진 문자 비율이 이보다 크면 그 쪽은 OCR
    max_pages: int = 300
    image_ocr: ImageOcrSettings = Field(default_factory=ImageOcrSettings)
    figure_fill: FigureFillSettings = Field(default_factory=FigureFillSettings)


class SectionSummarySettings(_Section):
    min_chars: int = 1500
    max_sections: int = 8
    key_points: str = "2~4"


class SummarySettings(_Section):
    chunk_chars: int = 6000
    max_chars: int = 60000
    key_points: str = "3~7"
    keywords: str = "5~10"
    sections: SectionSummarySettings = Field(default_factory=SectionSummarySettings)


class SearchSettings(_Section):
    page_size: int = 10
    chunk_chars: int = 800
    top_k: int = 10


class AskSettings(_Section):
    full_text_chars: int = 6000                 # 이 글자 수 이하 문서는 검색 없이 전문을 근거로 쓴다 (Gemma ctx 8192 기준)
    top_k: int = 5                              # 긴 문서에서 근거로 쓸 청크 수
    history_turns: int = 2                      # 프롬프트에 넣는 최근 대화 수


class HwpSettings(_Section):
    bin: str | None = ""
    timeout_s: int | float = 180
    profile: str = "print"
    backend: str = "svg"
    font_paths: list[str] = []


class OfficeSettings(_Section):
    bin: str | None = ""
    timeout_s: int | float = 180
    fonts: list[str] | None = None              # None·빈 목록 = office_fonts.DEFAULT_FONTS


class AiSettings(_Section):
    mode: str = "local"                         # local | fake
    timeout_s: int | float = 600
    # llamacpp·ocr·figure·llm·embedding 은 모델 정의 dict — 타입 없이 보존 (model_extra)


class JobsSettings(_Section):
    timeout_s: float = Field(default=1800, gt=0)


class Settings(_Section):
    jobs: JobsSettings = Field(default_factory=JobsSettings)
    server: ServerSettings = Field(default_factory=ServerSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    upload: UploadSettings = Field(default_factory=UploadSettings)
    extract: ExtractSettings = Field(default_factory=ExtractSettings)
    summary: SummarySettings = Field(default_factory=SummarySettings)
    search: SearchSettings = Field(default_factory=SearchSettings)
    ask: AskSettings = Field(default_factory=AskSettings)
    hwp: HwpSettings = Field(default_factory=HwpSettings)
    office: OfficeSettings = Field(default_factory=OfficeSettings)
    ai: AiSettings = Field(default_factory=AiSettings)
