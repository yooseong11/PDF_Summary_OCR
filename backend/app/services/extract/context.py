"""추출 한 번의 설정과 진행 상태 (예전엔 extract() 안의 지역 변수·클로저였다)."""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import NamedTuple

from ..ai import AIService

log = logging.getLogger("pdfbrief.extract")


class FigJob(NamedTuple):
    page: dict                      # 결과를 넣을 쪽
    block: dict                     # 바꿀 블록 (내용 빈 그림 블록 또는 쪽 전체 자리표시)
    png: bytes
    rect: list[float]               # 잘라낸 범위 (쪽 기준 0~1000) — Surya 좌표를 쪽 기준으로 되돌릴 때


@dataclass
class Ctx:
    ai: AIService
    on_progress: Callable[[dict], None] | None
    dpi: int                        # 쪽 전체를 OCR 용으로 그릴 해상도
    max_side: int                   # OCR·그림 읽기에 보내는 이미지의 긴 변 상한
    max_pages: int
    fig_on: bool                    # 그림 읽기(figure_fill) 사용 여부
    fig_min: float                  # 쪽 대비 이 비율 이상인 빈 블록만 그림으로 읽음
    fig_max: int                    # 쪽당 그림 읽기 상한
    fig_uncovered: float            # OCR 블록 밖 잉크가 이 비율 이상이면 쪽 전체를 그림으로 한 번 더
    crop_dpi: int
    pad: float                      # 그림을 자를 때 사방 여백 (쪽 대비 비율)
    models: list[str] = field(default_factory=list)      # 실제로 쓴 OCR·그림 읽기 모델 (순서 유지)
    jobs: list[FigJob] = field(default_factory=list)     # 모든 쪽을 처리한 뒤 한꺼번에 읽을 그림

    @classmethod
    def from_cfg(cls, cfg: dict, ai: AIService, on_progress=None) -> "Ctx":
        ex = cfg.get("extract", {})
        fx = ex.get("figure_fill", {}) or {}
        return cls(ai=ai, on_progress=on_progress,
                   dpi=int(ex.get("render_dpi", 150)), max_side=int(ex.get("max_side", 1600)),
                   max_pages=int(ex.get("max_pages", 300)),
                   fig_on=bool(fx.get("enabled", True)), fig_min=float(fx.get("min_area_ratio", 0.03)),
                   fig_max=int(fx.get("max_per_page", 8)), fig_uncovered=float(fx.get("uncovered_ink_ratio", 0.25)),
                   crop_dpi=int(fx.get("crop_dpi", 300)), pad=float(fx.get("crop_pad", 0.02)))

    def used(self, name: str) -> None:
        if name and name not in self.models:
            self.models.append(name)

    def emit(self, page: int, total: int, step: str) -> None:
        """진행 알림 {"page", "pages", "step"} — step: convert|text|ocr|figures (figures 는 page/pages 가 그림 번호)."""
        if self.on_progress is None:
            return
        try:
            self.on_progress({"page": page, "pages": total, "step": step})
        except Exception as e:                  # 진행 알림 실패가 추출을 막지 않게
            log.warning("progress callback failed: %s", e)
