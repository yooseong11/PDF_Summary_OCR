"""AI 모델 계층: OCR · 요약 LLM · 임베딩.

- LocalAI : llama.cpp llama-server 를 자동 실행 (bench 의 model_bench 모듈 재사용). 요약 LLM 은 로컬 모델만 (v0.16 ChatGPT 제거).
- FakeAI  : 모델 없이 결정적인 응답. 화면/API 개발과 자동 테스트용 (config ai.mode: fake 또는 PDFBRIEF_FAKE_AI=1).

모든 모델 호출은 한 번에 하나씩 (llama-server -np 1, 메모리 절약) — 내부 lock 으로 직렬화한다.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from collections import Counter

import httpx

from .. import config
from ..errors import AIFailed, AITimeout, AIUnavailable

from model_bench.text_blocks import BLOCK_MARKER as _BLOCK_MARKER

log = logging.getLogger("pdfbrief.ai")


class AIService:
    """인터페이스."""
    mode = "base"

    def ocr(self, png: bytes) -> tuple[str, str]:            # (텍스트, 모델 이름)
        raise NotImplementedError

    def chat(self, llm: str, system: str, prompt: str, schema: dict | None = None, on_text=None) -> tuple[str, str]:
        """on_text: 생성되는 본문 조각을 받을 때마다 호출 (화면 스트리밍용)."""
        raise NotImplementedError

    def embed(self, texts: list[str]) -> tuple[list[list[float]], str]:
        raise NotImplementedError

    def figure(self, png: bytes) -> tuple[str, str]:
        """그래프·도표·인포그래픽 조각 읽기 (원시 출력, 모델 이름). Surya 는 <|종류|><|x1|>… 형식으로 답한다."""
        raise AIUnavailable("그림 읽기 모델이 설정되지 않음")

    def embed_model(self) -> str:
        raise NotImplementedError

    def status(self) -> dict:
        raise NotImplementedError

    def shutdown(self) -> None:
        pass


def normalize_llm(llm: str) -> str:
    """요구사항 정의서 표기 'ollama' 는 로컬 모델과 같다."""
    return "local" if llm in ("local", "ollama") else llm


# =============================================================== 실제 모델
class LocalAI(AIService):
    mode = "local"

    def __init__(self, cfg: dict):
        from model_bench import llamacpp
        from model_bench.backends import ModelSpec

        self._ModelSpec = ModelSpec
        self.cfg = cfg
        ai = cfg.get("ai", {})
        lc = dict(ai.get("llamacpp") or {})
        if lc.get("server_bin"):
            lc["server_bin"] = str(config.resolve(lc["server_bin"]))
        llamacpp.configure(lc)                       # bench.yaml 대신 backend 설정 사용
        self.timeout = float(config.settings(cfg).ai.timeout_s)
        self.lock = threading.Lock()
        self.ocr_specs = [self._spec(m) for m in ai.get("ocr") or []]
        llm = ai.get("llm") or {}
        self.llm_specs = {k: self._spec(v) for k, v in llm.items() if k == "local"}   # 로컬 모델만 (외부 API 사용 안 함)
        self.embed_spec = self._spec(ai["embedding"]) if ai.get("embedding") else None
        self.figure_spec = self._spec(ai["figure"]) if ai.get("figure") else None

    def _spec(self, d: dict):
        d = dict(d)
        if d.get("server"):
            d["server"] = str(config.resolve(d["server"]))
        return self._ModelSpec.from_dict(d)

    def _client(self, spec):
        from model_bench.backends import Client
        return Client(spec, timeout=self.timeout)

    def _available(self, spec) -> tuple[bool, str]:
        return self._client(spec).available()

    def _call(self, what: str, spec, fn):
        """모델 호출 공통: 직렬화 + 시간 로그 + 오류 변환."""
        from model_bench.backends import BackendError
        from model_bench.llamacpp import LlamaCppError
        ok, why = self._available(spec)
        if not ok:
            raise AIUnavailable(f"{spec.name}: {why}")
        t0 = time.perf_counter()
        with self.lock:
            try:
                out = fn(self._client(spec))
            except httpx.TimeoutException as e:
                raise AITimeout(f"{spec.name} {what} 제한 시간({self.timeout:.0f}s) 초과") from e
            except (LlamaCppError, BackendError, httpx.HTTPError) as e:
                raise AIFailed(f"{spec.name} {what} 실패: {e}") from e
            finally:
                log.info("AI %s model=%s elapsed=%.2fs", what, spec.name, time.perf_counter() - t0)
        return out

    def ocr_spec(self):
        for s in self.ocr_specs:
            if self._available(s)[0]:
                return s
        reasons = "; ".join(f"{s.name}: {self._available(s)[1]}" for s in self.ocr_specs)
        raise AIUnavailable(f"사용 가능한 OCR 모델 없음 ({reasons})")

    def ocr(self, png: bytes) -> tuple[str, str]:
        spec = self.ocr_spec()
        prompt = spec.prompt if spec.prompt is not None else ""
        g = self._call("ocr", spec, lambda c: c.generate(prompt, images=[png]))
        return g.text, spec.name

    def chat(self, llm, system, prompt, schema=None, on_text=None):
        llm = normalize_llm(llm)
        spec = self.llm_specs.get(llm)
        if spec is None:
            raise AIUnavailable(f"설정에 없는 LLM: {llm}")
        opts = {}
        if schema:
            opts["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "result", "strict": True, "schema": schema}}
        g = self._call("chat", spec, lambda c: c.generate(prompt, system=system, options=opts, on_text=on_text))
        return g.text, spec.name

    def figure(self, png: bytes) -> tuple[str, str]:
        if not self.figure_spec:
            return super().figure(png)
        spec = self.figure_spec
        g = self._call("figure", spec, lambda c: c.generate(spec.prompt or "", images=[png], system=spec.system))
        return g.text, spec.name

    def embed(self, texts):
        if not self.embed_spec:
            raise AIUnavailable("임베딩 모델이 설정되지 않음")
        r = self._call("embed", self.embed_spec, lambda c: c.embed(texts))
        return r.vectors, self.embed_spec.name

    def embed_model(self) -> str:
        return self.embed_spec.name if self.embed_spec else ""

    def status(self) -> dict:
        def st(spec):
            ok, why = self._available(spec)
            return {"name": spec.name, "available": ok, "reason": None if ok else why}
        return {
            "mode": self.mode,
            "ocr": [st(s) for s in self.ocr_specs],
            "llm": {k: st(v) for k, v in self.llm_specs.items()},
            "embedding": st(self.embed_spec) if self.embed_spec else None,
            "figure": st(self.figure_spec) if self.figure_spec else None,
        }

    def shutdown(self):
        from model_bench.llamacpp import manager
        manager.stop()


# =============================================================== 가짜 모델
_WORD = re.compile(r"[가-힣A-Za-z][가-힣A-Za-z0-9]{1,}")
_STOP = set("그리고 그러나 하지만 또한 등의 있는 있다 한다 하는 위한 대한 통해 이를 것으로 것이다 있으며 되어 및 수 이 그 저 "
            "에서 으로 하여 한다. 대해 the and for with".split())


def _josa_strip(w: str) -> str:
    return re.sub(r"(은|는|이|가|을|를|의|에|에서|으로|로|와|과|도|만|이다|하여|한다|하고)$", "", w)


class FakeAI(AIService):
    """결정적 가짜 응답. 요약은 원문 문장·빈출 단어로 만든다 (실제 모델 품질과 무관)."""
    mode = "fake"
    delay_s = 0.0

    def ocr(self, png: bytes) -> tuple[str, str]:
        time.sleep(self.delay_s)
        h = hashlib.sha1(png).hexdigest()[:6]
        return (f"<PAGE><BLOCK>title[10, 10, 300, 40]<FORK>스캔 문서 {h}\n"
                f"<BLOCK>text[10, 50, 500, 200]<FORK>이 텍스트는 가짜 OCR 결과입니다. 실제 모델을 연결하면 이미지의 글자가 나옵니다.\n"
                f"문서 디지털화와 검색 품질 개선을 위한 예시 문장입니다.\n"
                f"<BLOCK>image[100, 300, 900, 700]<FORK>\n"), "fake-ocr"

    def chat(self, llm, system, prompt, schema=None, on_text=None):
        text, model = self._chat(llm, system, prompt, schema)
        for k in range(0, len(text), 16):                    # 실제 모델처럼 조각으로 흘려 보냄 (화면 개발용)
            if on_text:
                on_text(text[k:k + 16])
        return text, model

    def _chat(self, llm, system, prompt, schema=None):
        time.sleep(self.delay_s)
        text = prompt.rsplit("[문서]", 1)[-1]   # 마지막 [문서] 표시 뒤가 실제 문서
        sents = [s.strip() for s in re.split(r"(?<=[.!?다])\s+", re.sub(r"\s+", " ", text)) if len(s.strip()) > 10]
        words = [_josa_strip(w) for w in _WORD.findall(_BLOCK_MARKER.sub("", text))]
        common = [w for w, _ in Counter(w for w in words if len(w) >= 2 and w not in _STOP).most_common(12)]
        if not schema:
            return "\n".join(f"- {s}" for s in sents[:5]) or "- (내용 없음)", "fake-llm"
        if "summary" in schema.get("properties", {}):             # 구간 요약 (summarize.SECTION_SCHEMA)
            return json.dumps({"title": common[0] if common else "구간",
                               "summary": " ".join(sents[:2]) or "구간 내용이 짧습니다.",
                               "key_points": sents[2:4] or ["추가 설명 없음"]}, ensure_ascii=False), "fake-llm"
        cats = ["주제", "대상", "방법"]
        result = {
            "overview": " ".join(sents[:2]) or "문서 내용이 짧습니다.",
            "key_points": [{"title": (common[i] if i < len(common) else f"항목 {i + 1}"),
                            "description": sents[i + 2] if i + 2 < len(sents) else "추가 설명 없음"} for i in range(3)],
            "conclusion": sents[-1] if sents else "결론 없음",
            "keywords": [{"word": w, "category": cats[i % 3]} for i, w in enumerate(common[:8])],
        }
        return json.dumps(result, ensure_ascii=False), "fake-llm"

    def figure(self, png: bytes) -> tuple[str, str]:
        time.sleep(self.delay_s)
        # Surya 와 같은 형식 (실제 모델처럼 표는 닫는 태그를 생략)
        return ("<|Section-Header|><|0|><|0|><|1000|><|150|><h2>가짜 그래프</h2>"
                "<|Table|><|0|><|200|><|1000|><|1000|><table><tr><th>항목<th>값<tr><td>항목 A<td>10<tr><td>항목 B<td>20</table>"
                "<|im_end|>"), "fake-figure"

    def embed(self, texts):
        """문자 2-gram 해시 벡터 — 겹치는 글자가 많을수록 유사. 차원은 DB 컬럼(VECTOR(1024))과 같게."""
        out = []
        for t in texts:
            v = [0.0] * 1024
            s = re.sub(r"\s+", "", t)
            for i in range(len(s) - 1):
                v[int(hashlib.md5(s[i:i + 2].encode()).hexdigest(), 16) % 1024] += 1.0
            if not any(v):
                v[0] = 1.0                       # 빈 텍스트도 0벡터가 되지 않게 (코사인 거리 정의 불가)
            out.append(v)
        return out, "fake-embed"

    def embed_model(self) -> str:
        return "fake-embed"

    def status(self) -> dict:
        ok = {"available": True, "reason": None}
        return {"mode": self.mode, "ocr": [{"name": "fake-ocr", **ok}],
                "llm": {"local": {"name": "fake-llm", **ok}},
                "embedding": {"name": "fake-embed", **ok}, "figure": {"name": "fake-figure", **ok}}


def create(cfg: dict) -> AIService:
    return FakeAI() if config.settings(cfg).ai.mode == "fake" else LocalAI(cfg)
