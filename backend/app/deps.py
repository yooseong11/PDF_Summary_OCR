"""FastAPI 의존성: 라우터가 전역(config.get())을 직접 읽지 않고 앱에 붙은 값을 받는다.

create_app 이 app.state 에 설정(cfg)·AI 를 붙이고, 라우터는 Depends(get_cfg)·Depends(get_ai) 로 받는다.
테스트는 app.dependency_overrides 로 바꿀 수 있다.
"""
from __future__ import annotations

from fastapi import Request

from . import config
from .services.ai import AIService
from .settings import Settings


def get_cfg(request: Request) -> dict:
    """이 앱이 시작할 때 쓴 설정 dict (services 의 cfg 인자에 그대로 넘긴다)."""
    return request.app.state.cfg


def get_settings(request: Request) -> Settings:
    """같은 설정의 타입 있는 뷰 (활성 설정이면 검증은 한 번만 했음)."""
    return config.settings(request.app.state.cfg)


def get_ai(request: Request) -> AIService:
    return request.app.state.ai
