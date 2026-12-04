"""textutil: 글자 비교 도구와 [종류] 표시 제거 (키워드 위치·검색 청크·가짜 AI 가 같이 쓴다)."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest
from model_bench import text_blocks

from app.services import ai, search, summarize, textutil

APP = Path(__file__).resolve().parent.parent / "app"

SAMPLES = [
    "[제목] 사업 개요\n[본문] 첫 문단입니다.\n[표]\n| 항목 | 값 |\n[그림] 막대그래프",
    "표시 없는 옛 형식의 글\n둘째 줄",
    "[그림 설명] 사진\n[머리글]쪽 머리\n본문 중간에 [표] 가 나와도 줄 처음이 아니면 그대로",
    "", None,
]


@pytest.mark.parametrize("text", SAMPLES)
def test_strip_matches_the_marker_definition(text):
    """backend 가 쓰는 함수는 표시를 만드는 쪽(model_bench.text_blocks)의 정의와 결과가 같다 — 복사본이 아니다."""
    assert textutil.strip_block_markers(text) == text_blocks.strip_block_markers(text)
    assert textutil.strip_block_markers is text_blocks.strip_block_markers


def test_strip_removes_only_line_start_markers():
    got = textutil.strip_block_markers(SAMPLES[2])
    assert got.splitlines() == ["사진", "쪽 머리", "본문 중간에 [표] 가 나와도 줄 처음이 아니면 그대로"]
    assert textutil.strip_block_markers("[제목]없음") == "없음" and textutil.strip_block_markers(None) == ""


def test_callers_share_the_same_function():
    assert summarize.strip_block_markers is search.strip_block_markers is ai.strip_block_markers is textutil.strip_block_markers


def test_keyword_pages_and_chunks_ignore_markers():
    pages = [{"page_no": 1, "text": "[제목] 예산 계획\n[본문] 올해 예산은 증가했다."},
             {"page_no": 2, "text": "[표]\n| 예산 | 10 |"}]
    assert summarize.find_pages("예 산", pages) == [1, 2]                  # 공백 무시
    assert summarize.find_pages("제목", pages) == []                      # 표시 글자는 키워드가 아니다
    chunks = search.chunk_pages(pages, 800)
    assert chunks[0]["text"] == "예산 계획\n올해 예산은 증가했다." and "[" not in chunks[0]["text"].split("\n")[0]


def test_squash():
    assert textutil.squash(" A b\n\tC ") == "abc" and textutil.squash(None) == ""


def test_only_textutil_imports_the_marker_stripper_directly():
    """표시 제거(strip_block_markers·BLOCK_MARKER)의 import 지점은 textutil 하나 — 다른 서비스가 다시 bench 를 직접 들여오지 않게.
    (OCR 라벨 이름 BLOCK_LABELS 처럼 표시 제거와 무관한 import 는 허용)"""
    names = {"strip_block_markers", "BLOCK_MARKER"}
    offenders = []
    for path in APP.rglob("*.py"):
        if path.name == "textutil.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module == "model_bench.text_blocks" \
                    and names & {a.name for a in node.names}:
                offenders.append(f"{path.relative_to(APP)}:{node.lineno}")
    assert not offenders, offenders
