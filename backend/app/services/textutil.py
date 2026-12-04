"""여러 서비스가 같이 쓰는 작은 글자 도구.

쪽 텍스트의 `[제목]`·`[표]` 같은 종류 표시를 떼는 `strip_block_markers` 도 여기서 가져다 쓴다 — 정의는 bench 의
model_bench.text_blocks 한 곳이고(표시를 만드는 쪽과 같은 파일), backend 는 이 모듈로만 들여온다.
"""
from __future__ import annotations

import re

from model_bench.text_blocks import strip_block_markers  # noqa: F401  (재내보내기)

_WS = re.compile(r"\s+")


def squash(t: str | None) -> str:
    """공백을 모두 지우고 소문자로 — 줄바꿈·띄어쓰기가 달라도 같은 글인지 비교할 때."""
    return _WS.sub("", t or "").lower()
