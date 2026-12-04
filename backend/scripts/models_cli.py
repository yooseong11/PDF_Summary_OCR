"""백엔드가 쓸 모델 확인·다운로드.

  uv run python -m scripts.models_cli status   # config.yaml 의 모델별 준비 상태
  uv run python -m scripts.models_cli pull     # 없는 모델 파일(GGUF) 다운로드 (Hugging Face → HF 캐시, bench 와 공유)
"""
from __future__ import annotations

import sys

from app import config
from app.services.ai import LocalAI


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "status"
    cfg = config.with_patch({"ai": {"mode": "local"}})
    ai = LocalAI(cfg)
    specs = [("OCR", s) for s in ai.ocr_specs] + [(f"LLM({k})", s) for k, s in ai.llm_specs.items()]
    if ai.embed_spec:
        specs.append(("임베딩", ai.embed_spec))
    if ai.figure_spec:
        specs.append(("그림 읽기", ai.figure_spec))

    if cmd == "pull":
        from model_bench import llamacpp
        for role, s in specs:
            for ref in (s.gguf, s.mmproj):
                if ref and llamacpp.local_path(ref) is None:
                    print(f"↓ {role} {s.name}: {ref}", flush=True)
                    llamacpp.download(ref)
        print("완료. 상태 확인: uv run python -m scripts.models_cli status")
        return 0

    for role, s in specs:
        ok, why = ai._available(s)
        print(f"{'✓' if ok else '✗'} {role:9} {s.name:36} {'' if ok else '← ' + why}")
    print("\nOCR 은 위에서부터 사용 가능한 첫 모델을 씁니다. 설정: backend/config.yaml")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
