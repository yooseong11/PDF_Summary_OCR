"""LocalAI 설정 해석·상태 보고 (모델 서버는 띄우지 않는다 — 없는 파일만 지정)."""
import pytest

from app import config
from app.errors import AIUnavailable
from app.services.ai import LocalAI

MISSING = "hf://nobody/none-GGUF/none.gguf"


def make(patch):
    return LocalAI(config.with_patch({"ai": {"mode": "local", **patch}}))


def test_status_reports_missing_models_without_starting_servers():
    ai = make({"ocr": [{"name": "o", "gguf": MISSING}], "llm": {"local": {"name": "l", "gguf": MISSING}},
               "embedding": {"name": "e", "gguf": MISSING}})
    st = ai.status()
    assert st["ocr"][0]["available"] is False and "미설치" in st["ocr"][0]["reason"]
    assert st["llm"]["local"]["available"] is False and st["embedding"]["available"] is False


def test_unavailable_models_raise_msg04():
    ai = make({"ocr": [{"name": "o", "gguf": MISSING}], "llm": {"local": {"name": "l", "gguf": MISSING}}})
    with pytest.raises(AIUnavailable) as e:
        ai.ocr(b"png")
    assert e.value.msg_id == "MSG-04" and "사용 가능한 OCR 모델 없음" in e.value.detail
    with pytest.raises(AIUnavailable):
        ai.chat("local", "s", "p")


def test_relative_server_path_resolved_from_backend_dir():
    ai = make({})
    unl = next(s for s in ai.ocr_specs if s.name.startswith("unlimited"))
    assert unl.server.endswith("bench/.vendor/llama.cpp/build/bin/llama-server") and "/backend/../" not in unl.server
