"""여러 서비스가 같이 쓰는 작은 글자 도구."""
from __future__ import annotations

import re

_WS = re.compile(r"\s+")


def squash(t: str | None) -> str:
    """공백을 모두 지우고 소문자로 — 줄바꿈·띄어쓰기가 달라도 같은 글인지 비교할 때."""
    return _WS.sub("", t or "").lower()
