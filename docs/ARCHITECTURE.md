# ARCHITECTURE.md

## 기술 스펙 (프로젝트 전체)

프로그램 이름: **Dr.Doc (똑똑)** — 내부 식별자(DB·환경변수·패키지)는 `pdfbrief` 그대로.

| 영역 | 스펙 | 상태 |
|---|---|---|
| 프론트엔드 | React 19 + TypeScript + Vite, Axios, pdf.js(미리보기) — `frontend/`, 포트 3000 | 구현 (가짜 AI 로 화면 검증) |
| 백엔드 | Python ≥3.10, FastAPI + uvicorn, uv — `backend/`, 포트 8000, 실행 `uv run python -m app` | 구현 (가짜 AI 로 API 검증) |
| HTTPS | 선택 (기본 끔). `HTTPS_ENABLED`·`SSL_CERTFILE`·`SSL_KEYFILE` (config.yaml `server` 보다 우선), 로컬 인증서는 mkcert. 프론트 프록시는 `API_URL=https://…` + `NODE_EXTRA_CA_CERTS`/`API_INSECURE` | D18 |
| DB | **PostgreSQL 16 + pgvector 0.5+ · pg_trgm**, 드라이버 psycopg 3 (연결 풀). Docker `pgvector/pgvector:pg16`, 컨테이너 `pdfbrief-db`, 127.0.0.1:5432, 접속 정보 `.env` DATABASE_URL | D12 (D8 대체) |
| 텍스트 추출 | PyMuPDF 텍스트 레이어 우선 + 쪽 구조 분석으로 OCR 대상 선정 → OCR 이 비운 그림은 그림 읽기 모델로 채움. 결과는 쪽마다 블록(제목·본문·표·그림, 읽기 순서, 표는 마크다운). HWP/HWPX 는 rhwp, Office(docx/xlsx/pptx/doc/xls/ppt)는 LibreOffice 로 PDF 변환 후 같은 경로 | D3, D13, D14, D15, D17, D21 |
| 모델 서빙 | **llama.cpp `llama-server`** (백엔드가 자동 기동/종료), GGUF. 외부 AI API 는 쓰지 않음 (v0.16 ChatGPT 제거) | D6, D7, D20 |
| OCR 모델 | 1순위 Unlimited-OCR-2 Q6_K (패치 llama.cpp b11913) → 없으면 Gemma 4 E2B 비전 | 후보 (최종 선정 전) |
| 그림 읽기 모델 | **Surya 2.5 Q8_0** (`ai.figure`, Datalab, `--special`) — OCR 이 비워 둔 그래프·인포그래픽 블록과 본문 쪽의 그림 영역(기본 켬)을 조각마다 1회 판독. 가중치 라이선스 확인 필요 | D17 (D15 의 Gemma 대체) |
| 임베딩 모델 | bge-m3 Q8_0 (1024차원) — **유사 문서 검색(FR-14)** 용. 서버 한도 `-ub/-b 2048` (기본 512 로는 표 많은 청크가 거절됨, v0.26) | 후보, D23 |
| 요약 LLM | Gemma 4 E2B-it UD-Q4_K_XL (thinking 끔) — 로컬 모델만 | 후보, D20 |
| 모델 벤치 | `bench/` — uv, pytest, Streamlit, plotly, PyMuPDF, huggingface_hub | 구현 완료 (`BENCH_GUIDE.md`) |
| 실행 환경 | 요구사항 NFR-03: **Windows 10, GPU 없음(CPU), RAM 16GB**. 개발: M1 Pro 16GB, GTX 1060 3GB | CPU 전용은 `extra_args: ["-ngl","0"]` |
| 브라우저 | 최신 Chrome (데스크톱) | NFR-04 |

## 저장소 구조

```
README.md (설치·실행), BENCH_GUIDE.md (모델 벤치 가이드), CLAUDE.md
deliverables/ 과제 산출물 (WBS, 요구사항·아키텍처·화면 정의서, ERD, 테스트, 매뉴얼)
docs/        PRD · DEV_PLAN · DEVLOG · ARCHITECTURE · references/(과제 가이드, 요구사항 정의서, 화면 정의서)
report/      작업 보고서
frontend/    React 화면 (SCR-01~05)
backend/     FastAPI (IF-01~06) — config.yaml(모델·제한값), migrations/(물리 스키마 변경 이력), app/{routers,services}, tests/
bench/       모델 선정용 단위 테스트·벤치마크 (backend 가 model_bench 모듈을 재사용)
```

## 시스템 구성

```
브라우저(React, :3000) ──Axios /api──▶ Vite 프록시 ──▶ FastAPI(:8000)
                                                      ├─ services/extract   inputs(검증·HWP·Office 변환) / text(PDF 텍스트 레이어) / ocr(OCR·그림 읽기)
                                                      ├─ services/summarize 키워드·요약 (긴 문서는 분할→병합)
                                                      ├─ services/search    청크 임베딩 · 유사 문서
                                                      ├─ services/export    .txt / .pdf(한글 폰트)
                                                      ├─ services/ai        LocalAI ─▶ model_bench.llamacpp ─▶ llama-server (OCR·LLM·임베딩, 동시 max_loaded 개)
                                                      │                     └─ FakeAI(개발·테스트)
                                                      └─ db (psycopg 3 풀) ─▶ PostgreSQL 16 + pgvector (Docker, 127.0.0.1:5432)
```

### 처리 흐름 (화면 정의서 2장)
1. 화면이 파일을 고르면 즉시 형식·크기 검사, pdf.js 로 미리보기 + 스캔 페이지 여부 판별(처리 단계 문구용)
2. IF-01: 확장자 + 파일 서명 검증 → 페이지별 텍스트 레이어 추출, 글자 < 20자 페이지만 OCR → DB 저장
3. IF-02: 원문 ≤ 6,000자면 한 번에, 넘으면 조각별 메모(map) → 메모 합쳐 최종 JSON(reduce). 키워드 페이지는 백엔드가 원문에서 직접 찾음.
   요약 방식 '구간별'(`mode=sections`)이면 조각 메모 대신 내용 구간마다 요약(JSON) → 구간 요약을 합쳐 최종 JSON (D19)
4. IF-02 응답 후 백그라운드에서 청크 임베딩 저장 (유사 문서 검색용, 실패해도 요약에 영향 없음). 유사도 계산은 pgvector(`<=>`, HNSW)
5. 화면은 IF-04 로 원문·요약·키워드를 받아 SCR-03/04 표시

### DB (물리 ERD — FR-12)
근거: `deliverables/200_분석설계/260. ERD` (물리 ERD 다이어그램). DDL: `backend/migrations/` (백엔드 시작 시 아직 안 한 것만 번호순 적용 — D26).

| 테이블 | PK | 주요 컬럼 (타입·제약) | 인덱스 |
|---|---|---|---|
| documents | id BIGINT IDENTITY | file_name VARCHAR(255), stored_path TEXT UNIQUE, file_size INT >0, file_type ∈ {pdf,image}, page_count INT >0, ocr_used BOOL, ocr_model VARCHAR(100)?, extract_s NUMERIC(8,2)?, created_at TIMESTAMPTZ, index_status ∈ {pending, ok, failed}? · index_error VARCHAR(300)? · indexed_at? (v0.26 유사 검색 색인 결과) | created_at DESC, file_name trgm GIN |
| pages | (document_id, page_no ≥1) | text TEXT ('[종류] 내용' 형식), source ∈ {text_layer, ocr}, blocks JSONB? ([{type, text, bbox 0~1000, rescued}], v0.14) | — |
| summaries | (document_id, mode) (v0.22) | overview TEXT, key_points JSONB(array), conclusion TEXT, mode ∈ {default, sections} (v0.15), sections JSONB(array, 기본 `[]`, v0.15), llm ∈ {local, openai} (새 요약은 local 만, openai 는 이전 저장분), llm_model VARCHAR(100), elapsed_s NUMERIC(8,2)?, created_at | — |
| keywords | (document_id, mode, idx SMALLINT ≥0) (v0.22) | mode ∈ {default, sections} (요약 결과별), word VARCHAR(100), category VARCHAR(50), pages INTEGER[] | word·category trgm GIN, pages GIN |
| chunks | (document_id, idx ≥0) | page_no INT, text TEXT, model VARCHAR(100), embedding VECTOR(1024) | model, embedding HNSW(cosine) |

documents 1─1..N pages · 1─0..2 summaries(방식마다 1건, 같은 방식으로 다시 요약하면 그 방식만 덮어씀, v0.22) · 1─0..N keywords(요약 결과별) · 1─0..N chunks. 모두 ON DELETE CASCADE.
원본 파일은 DB 밖 `backend/data/uploads/{uuid}.{확장자}` (stored_path 가 가리킴).

## 설계 결정

### D1. 모델 벤치를 `bench/` 독립 프로젝트로 분리 (2026-11-27)
- 앱(backend/frontend)과 의존성·수명주기가 달라 분리. 백엔드 착수 시 `model_bench.backends` 어댑터는 재사용 후보.

### D2. 모델 백엔드 복수 지원 (2026-11-27, D6 으로 기본값 변경)
- 가이드는 Ollama API 지정. 하지만 **Unlimited-OCR-2 GGUF 는 Ollama·메인라인 llama.cpp 에서 로드 불가**
  (llama.cpp b11913 + 커뮤니티 패치 필요, `AtomicChat/Unlimited-OCR-2-GGUF` 모델카드).
- 따라서 llama.cpp `llama-server`(OpenAI 호환) 경로가 필요하다 → D6 에서 기본 엔진으로 채택. Unlimited-OCR-2 는 모델별 `server` 로 패치 빌드 바이너리를 지정.
- 패치 버전 고정: 모델카드가 정확도를 측정한 원본 패치(sha256 `dcdac02e…`, 패치 저장소 rev `e9f7f4388b`). 2026-11-01 갱신본(`f2c337…`)은
  Vulkan 최적화(`tools/mtmd/models/deepseekocr.cpp`)만 추가됨 — Vulkan 빌드가 필요할 때만 사용. 빌드 스크립트가 해시를 검증.
- 백엔드 종류: `llamacpp`(자동 기동, 기본) / `openai`(이미 떠 있는 서버) / `ollama`(비교용).
- 서비스에 Unlimited-OCR-2 를 채택하면 배포 시 패치된 llama.cpp 빌드가 필요해짐 → Windows/GTX 1060 장비 배포 난이도 상승. 선정 시 고려.

### D6. llama.cpp 를 기본 모델 엔진으로 (2026-11-27)
- 팀 결정: Ollama 보다 llama.cpp 를 주로 사용. 벤치의 기본 backend 를 `llamacpp` 로 변경.
- 방식: 하네스가 모델별로 `llama-server` 프로세스를 **직접 띄우고 끈다** (GGUF 경로·mmproj·ctx·thinking 을 인자로).
  동시에 1개만 유지 → 3GB GPU 에서도 측정 가능하고, 측정 대상 프로세스가 명확해짐.
- 모델 파일은 `hf://owner/repo/file.gguf` 로 지정하고 huggingface_hub 로 받는다 (HF 캐시 공유, 이어받기).
- thinking 제어: `--reasoning off|on`. Gemma 4 는 기본 thinking — `off` 시 요약 첫 토큰 0.3s, `on` 시 ~14s (M1 Pro).
- 메모리: `-lv 4` 로그의 memory breakdown 을 파싱해 필요 GPU/RAM 을 기록 (Ollama `/api/ps` 보다 정확, VRAM 판단 근거).
- 반복 측정 공정성: 요청에 `cache_prompt: false`.
- 서비스(백엔드) 단계에서도 같은 방식(llama-server + OpenAI 호환 API)을 쓰면 벤치 결과를 그대로 신뢰할 수 있음 → 백엔드 설계 시 우선 검토.
- Ollama 대비 장점: 최신 모델 지원이 빠름, 양자화·ctx·GPU 층 수를 직접 제어, Unlimited-OCR-2 같은 패치 빌드도 같은 경로로 사용.

### D3. 텍스트 추출은 "텍스트 레이어 우선, 없으면 OCR" (제안, 2026-11-27)
- 디지털 PDF 는 PyMuPDF 로 텍스트 레이어를 즉시·정확히 얻을 수 있다(샘플에서 CER 0). OCR 은 스캔본/이미지에만 적용하면 비용이 크게 준다.
- 벤치에서도 PDF 텍스트 레이어를 유사 정답(ground truth)으로 사용.

### D4. Gemma 4 는 Ollama 에서 기본으로 thinking 출력 → `think: false` (2026-11-27)
- 기본 상태에서 숨은 추론(약 2,000자)을 먼저 생성해 요약 첫 답변 토큰까지 ~15초(M1 Pro). `think: false` 시 ~2초.
- 키워드 커버리지·한국어 비율은 동일(샘플 기준) → 서비스에선 `think: false` 가 기본값 후보. `think: true` 는 Ollama 가 거부함(기본값을 쓰려면 생략).

### D5. 벤치 자원 측정 방식
- 측정 대상 = 백엔드 포트를 LISTEN 중인 프로세스 + 자식 프로세스(모델 러너). 이름 매칭은 LM Studio 등 다른 서버가 섞여 부정확했음.
- 실행 전 다른 Ollama 모델 언로드(`isolate`). Ollama `/api/ps` 의 메모리 값은 Gemma 4 에서 과소 보고 → RSS/VRAM 피크를 기준으로 함.

### D7. 백엔드는 bench 의 `model_bench` 모듈을 재사용 (2026-11-28)
- `backend/pyproject.toml` 에서 `../bench` 를 editable path 의존성으로 사용. llama-server 자동 기동·메모리 파싱·HF 다운로드 등
  벤치에서 검증한 코드를 그대로 쓰고, 모델 항목 형식도 `bench.yaml` 과 같아 후보를 그대로 옮길 수 있다.
- `model_bench.llamacpp.configure()` 로 bench.yaml 대신 backend `config.yaml` 의 llama.cpp 설정을 주입, `Client(timeout=)` 으로 AI 제한 시간(NFR-02) 적용.
- 대가: 백엔드 설치 시 bench 의 의존성(streamlit 등)도 함께 설치됨. 필요해지면 공통 부분을 별도 패키지로 분리.
- 모델 호출은 lock 으로 한 번에 하나 (`-np 1`, 메모리 절약). `max_loaded` 개까지 서버를 유지(기본 1 → OCR·LLM·임베딩 전환 시 재로딩).

### D8. ~~저장소는 SQLite, 유사 검색은 numpy 코사인~~ (2026-11-28, **D12 로 대체**)
- 요구사항이 단일 사용자 로컬 실행·인증 없음이라 별도 DB 서버 불필요. 임베딩은 BLOB 으로 저장하고 검색 시 전부 읽어 행렬곱 — 문서 수천 건까지 충분.
- 질의 검색 = 질의 벡터와 각 문서 청크의 최대 유사도, 문서 기준 검색 = 그 문서 청크 평균 벡터 (자기 자신 제외).

### D9. API 는 요구사항 정의서대로 동기 호출, 진행 단계는 화면이 판단 (2026-11-28)
- IF-01 은 추출까지 끝내고 응답(document_id, ocr_used), IF-02 는 요약까지 끝내고 응답 — 정의서 형식 유지.
- 처리 단계 표시: 업로드 진행률(Axios onUploadProgress) 100% → '텍스트 추출 중', 화면이 pdf.js 로 미리 본 결과
  텍스트가 없는 페이지가 있으면 'OCR 인식 중'. IF-01 응답 후 '요약 중'.
- 다시 시도: 업로드가 끝났으면 IF-02 만 재호출 (요약하기 버튼도 동일 — 모델을 바꿔 재시도 가능).

### D10. LLM 출력은 JSON 스키마로 강제, 키워드 위치는 백엔드가 계산 (2026-11-28)
- `response_format: json_schema` (llama-server 문법 제약 / OpenAI structured output). 깨지면 1회 재요청 후 MSG-04.
- 소형 모델은 페이지 번호를 틀리기 쉬워, 키워드의 원문 페이지는 원문 텍스트에서 공백·대소문자 무시로 직접 찾는다 (FR-05).
- OCR 출력의 레이아웃 태그(`<BLOCK>종류[좌표]<FORK>` 등)는 추출 단계에서 제거하고 줄바꿈은 유지.

### D11. 가짜 AI 모드 (2026-11-28)
- `ai.mode: fake` 또는 `PDFBRIEF_FAKE_AI=1`: 모델 없이 결정적 응답(원문 문장·빈출 단어 기반). 화면/API 개발, 자동 테스트,
  모델이 없는 팀원의 화면 확인용. 화면 상단에 '가짜 AI 모드' 표시.

### D12. PostgreSQL 16 + pgvector 로 전환 (2026-11-30, 팀 결정)
- 근거: 아키텍처 정의서(220)·물리 ERD(260)·운영자 매뉴얼(530). 스키마는 ERD 3장 컬럼 정의를 그대로 옮김 (`backend/schema.sql`).
- 드라이버 psycopg 3 + psycopg_pool(최대 5), pgvector 어댑터. 시작 시 스키마 자동 적용 → 접속 실패면 백엔드가 시작하지 않고 이유를 로그에 남김.
  실행 중 DB 끊김(OperationalError, PoolTimeout)은 503 + MSG-05.
- 목록 검색(IF-03): ILIKE + pg_trgm GIN. 검색어의 `%`·`_`·`\` 는 이스케이프해 글자 그대로 찾음 (DF-04, MIG-05).
  목록·유사 검색 결과의 키워드·요약 여부는 문서별 반복 조회 대신 `ANY(ids)` 한 번으로.
- 유사 검색(IF-06): `ORDER BY embedding <=> q LIMIT k*20` 으로 HNSW 인덱스를 타고, 문서별 최고 점수로 묶음. 문서 기준은 `AVG(embedding)`.
  임베딩 차원은 VECTOR(1024) 고정 → 차원이 다른 모델로 바꾸면 스키마 변경 필요 (색인 시 미리 검사해 이유를 남김). 가짜 AI 임베딩도 1024차원.
- 컬럼 길이(VARCHAR) 초과값은 앱이 잘라 저장 (키워드 100자·분류 50자·파일명 255자는 확장자 유지).
- TIMESTAMPTZ 는 UTC 로 저장되고, API 는 이 PC 현지 시각으로 돌려줌 (목록의 업로드일이 하루 밀리지 않게).
- 테스트: 운영 DB 와 분리된 `pdfbrief_test` (MIG-09). 이름이 `_test` 로 끝나지 않으면 테스트가 거부. 테스트마다 TRUNCATE.
- 산출물과 다른 점: 운영자 매뉴얼은 `docker cp schema.sql` 로 테이블을 만들지만, 백엔드가 자동 적용하므로 이 단계는 선택 (v0.29 부터 파일은 `migrations/001_baseline.sql`, psql 로 직접 넣어도 되지만 `schema_version` 에는 기록되지 않으니 `python -m app.migrations` 를 쓸 것).

### D13. 한글(.hwp/.hwpx)은 PDF 로 변환해 기존 경로로 처리 (2026-11-30)
- 변환기: rhwp 네이티브 바이너리 (v0.08 오지훈). 업로드 검증 → `to_pdf` → PDF 추출 경로. 변환 실패·시간 초과는 MSG-03.
- 저장: 원본 `data/uploads/<uuid>.hwp(x)` + 변환본 사이드카 `<uuid>.pdf` (같은 이름). DB `file_type='hwp'`, page_count 등은 변환본 기준.
- `/file` 은 HWP 면 변환 PDF 를 돌려준다(브라우저가 HWP 를 못 그림). 사이드카가 없으면 다시 변환해 저장.
- 화면: 업로드 전에는 HWP 를 그릴 수 없어 안내 문구 → IF-01 응답 후 `/file` 로 변환 PDF 를 받아 미리보기 교체.
- `/api/config.hwp` 로 변환기 준비 여부를 알려 변환기 없는 PC 에서는 선택 즉시 안내.

### D14. PDF 구조 분석으로 OCR 대상을 고른다 (2026-11-30)
- 배경: '글자 20자 이상 쪽은 OCR 안 함' 규칙은 본문이 있는 쪽의 그래프·캡처 속 글자를 놓치고, 빈 쪽은 OCR 로 낭비. 전부 OCR 은 너무 느림.
- 참고: Datalab Marker (텍스트 레이어 우선 + 레이아웃 분석 후 필요한 블록만 OCR). 우리는 레이아웃 모델 대신 **PDF 내부 이미지 정보(PyMuPDF)** 로 판단 — 모델·라이선스 부담 없음.
- 규칙: 위 DEVLOG v0.12 참고. 기준값은 `config.yaml extract.image_ocr` (min_area_ratio 2%, repeat_pages 3, covered_chars 20 …).
- ~~그림 영역 OCR 은 기본 끔~~ → **v0.16 부터 기본 켬, 화면 선택 제거** (D20). IF-01 폼 `image_ocr=false` 로 문서마다 끌 수 있음 (API 전용).
  빈 쪽 건너뛰기·띄어쓰기 복원·깨진 텍스트 레이어 감지는 항상 적용.
- 띄어쓰기 복원: rhwp 는 공백 문자 없이 글자를 좌표에 찍음(단어 안 간격 ≤0, 단어 사이 ≈6pt@13pt) → 간격 > 글자 크기×0.25 이면 공백 삽입.
- 한계: 통계 보고서처럼 그래프가 많은 문서는 그림 영역이 많아 느려짐. (인포그래픽 쪽이 소제목만 나오던 문제는 D15 로 해결)

### D15. OCR 이 비워 둔 그림은 비전 LLM 으로 읽어 채운다 (2026-11-30)
- 원인 (실제 모델 확인): Unlimited-OCR-2 출력은 `<BLOCK>종류[x0,y0,x1,y1]<FORK>내용` (좌표 0~1000) 이고, 그래프·도표는 `image` 블록으로 **내용 없이** 표시만 한다.
  해상도를 올리거나 그래프만 잘라 줘도 같음 → 인포그래픽 쪽은 제목만 남고, 그림 영역 OCR 도 효과 없음.
- 해결: OCR 출력 블록을 해석해 내용이 빈 큰 `image` 블록(쪽 넓이 3% 이상, 쪽당 최대 8개, `extract.figure_fill`)을 좌표대로 잘라 `ai.figure` 로 읽어 그 자리에 `[그림]` + 결과.
  D14 의 그림 영역(본문 쪽 그래프)도 같은 모델로. Gemma 4 E2B 비전은 그래프 한 장을 1~6초에 값까지 정확히 읽음 (Unlimited 로 쪽 전체를 다시 읽는 것보다 빠르고 정확).
- 처리 순서: 모든 쪽 OCR → 모아 둔 그림을 한꺼번에 그림 읽기 (llama-server 동시 1개라 모델 전환을 1번으로). 그림 읽기 실패는 로그만 남기고 그 그림만 비움.
- 기록: `pages.source` 는 그대로(ocr / text_layer), 본문 쪽에서 채운 그림 수는 `ocr_regions`, `ocr_model` 은 쓴 모델을 ' + ' 로 연결.
- 한계: 비전 LLM 이라 드물게 값을 잘못 읽을 수 있음(OCR 보다 환각 위험). 지도·복잡한 도식은 값과 항목 짝이 끊겨 나오기도 함 (8쪽 시도별 지도).
- 보완 (v0.13): OCR 모델이 그래프를 빈 블록으로도 표시하지 않고 건너뛰는 경우가 있음 → 내용 빈 블록은 종류 무관하게 채우고,
  OCR 블록 밖에 잉크(배경색과 다른 픽셀)가 25% 이상 남으면 쪽 전체를 그림 읽기로 한 번 더. 그림 읽기 모델의 '글자 없음' 답은 버림.

### D16. 요약은 '간단 요약' 이 아니라 '근거 있는 분석' 으로 (2026-11-30)
- 사용자 피드백: 요약이 지나치게 간략하고 그래프·표 내용을 다루지 않음.
- 프롬프트: 수치 원문 인용, [그림] 의 그래프·표도 비교·최고/최저·증감 분석, 개요 3~4문장 · 핵심 4~6개(2~3문장, 수치 근거) · 결론 2~3문장.
  '문서에 없는 내용 금지' 는 유지 (분석을 요구하면 배경지식으로 채우려는 경향 → 근거 없는 추측 금지를 명시).
- 출력이 길어져 LLM `max_tokens` 3072 (입력 조각 6000자 + 출력이 ctx 8192 안에 들도록).

### D17. ojh-sub 통합: 블록 구조·Surya 1회 판독·진행 스트리밍·실문서 벤치 (2026-12-01 팀 회의)
- 배경: 팀원(오지훈) 브랜치 ojh-sub 는 Unlimited=레이아웃, Surya=조각 판독, 3회 투표·띠 분할·덩어리 검출·LM 표 복원으로 정확도를 올렸지만
  인포그래픽 1장에 74~247초. dev_lsh 는 PyMuPDF 구조 분석 + 빈 블록 1회 판독으로 빠름. 팀 결정: **dev_lsh 를 바탕으로 합친다**.
- 가져온 것: ① 실문서 벤치 `bench/samples_real` + `model_bench/layout_bench.py` (+ 그래프 값 검사 `chart_values` 추가)
  ② 업로드 진행 스트리밍 (IF-01 `?stream=1`, NDJSON) ③ 블록 저장 `pages.blocks` + 원문 블록 표시·마크다운 표·미리보기 겹쳐 보기
  ④ 텍스트 경로의 제목·표·읽기 순서 (`model_bench.routing.blocks_from_lines`) ⑤ Surya 출력 파서 `services/extract/ocr/surya.py`.
- 바꾼 것: 그림 읽기 모델 Gemma 4 비전 → **Surya 2.5**, 조각마다 **1회만** 읽음 (3회 투표·띠 분할·덩어리 검출·LM 표 복원은 속도 때문에 버림).
  Surya 의 `<table>` 은 마크다운 표 블록으로, 쪽에 이미 있는 글과 같은 조각은 뺀다. 그림 읽기 결과는 `rescued=true` → 화면 '그림 판독'.
- 유지한 것: dev_lsh 의 쪽 판단(D14 — 20자 기준, 빈 쪽 건너뜀, 깨진 텍스트 감지, 띄어쓰기 복원, 그림 영역은 선택), 블록 밖 잉크 검사(D15 보완).
  ojh-sub 의 '100자·이미지 25%' 라우팅은 쓰지 않음 (`classify_page` 는 bench 에만 남김). Unlimited 양자화는 Q6_K 유지 (Q4_K 는 벤치로 확인 후 결정).
- 표: 선으로 그린 표는 PyMuPDF `find_tables` 칸에 띄어쓰기를 복원한 줄을 넣어 마크다운으로. 병합 칸 때문에 어긋난 열은
  '어느 행에서도 둘 다 차지 않는 이웃 열' 을 합치고, 칸 나누기로 글자의 20% 이상을 잃으면 표로 바꾸지 않는다(원문 보존 우선).
  OCR 의 HTML 표도 마크다운으로 (빈 칸은 그대로, Surya 처럼 '?' 를 넣지 않음).
- 텍스트 형식: `[제목] …`, `[표]\n| … |` — 요약 LLM 이 구조를 알게 함. 키워드 위치 찾기·검색 색인·요약 결과에서는 표시를 뺀다.
- 라이선스: Surya 코드 Apache-2.0, 가중치 수정 OpenRAIL-M (연 매출·투자 500만 달러 미만 무료, 그 이상 유료) — 관공서 배포 전 확인 필요.
- 한계·확인 필요: Surya 1회 판독의 정확도·속도는 실측 전 (사용자 측정 — `test_layout_bench`). 블록 겹쳐 보기의 좌표는 OCR 모델 좌표 그대로.

### D18. HTTPS 는 환경변수로 켜는 선택 기능 (2026-12-01 요청)
- 기본 끔 — 설정이 없으면 예전과 완전히 같다 (http, `uvicorn app.main:app` 실행도 그대로).
- `HTTPS_ENABLED=1` + `SSL_CERTFILE`·`SSL_KEYFILE`. 환경변수가 config.yaml `server.https/certfile/keyfile` 보다 우선 (PDFBRIEF_FAKE_AI 와 같은 방식).
- 실행기 `python -m app` 이 TLS 인자를 넣어 uvicorn 을 띄운다. 켜져 있는데 파일이 없으면 이유를 로그에 남기고 종료(exit 1),
  `uvicorn app.main:app` 으로 직접 띄워 TLS 가 빠지면 시작 단계에서 거부 — DB 접속 실패와 같은 방식 (조용히 http 로 뜨지 않게).
- 프론트: 코드 수정 없이 설정으로 — `API_URL=https://…` 이면 vite 프록시가 HTTPS 로 전달. Node 는 OS 인증서 목록을 쓰지 않으므로
  mkcert 인증서는 `NODE_EXTRA_CA_CERTS=$(mkcert -CAROOT)/rootCA.pem` (검증 유지, 권장) 또는 `API_INSECURE=1` (검증 생략, 로컬 전용).
- 비밀 관리: `*.pem`·`*.key`·`*.crt`·`certs/` 는 .gitignore, 새 변수는 `backend/.env.example` 에 주석으로.

### D19. 요약 방식 선택: 기본 / 구간별 (2026-12-01 사용자 요청)
- 배경: 문서 길이·구성과 관계없이 요약이 항상 하나로 나옴. 내용 구간이 있는 문서는 구간마다 요약을 보고 싶다는 요구.
- 선택: 요약 시작 전 화면에서 '요약 방식' 을 고른다 — **기본**(기존과 똑같음) / **구간별**. IF-02 요청에 `mode: "default" | "sections"` (생략하면 default).
- 구간 나누기 (`summarize.split_sections`, 규칙 기반 — LLM 을 부르지 않음):
  1. 경계 후보 = 추출 텍스트의 `[제목]` 블록 (D17 의 블록 구조). 표시가 없는 문서(v0.13 이전 저장분 등)는 '제1장·Ⅰ.·II.' 같은 번호 큰 제목(40자 이하 줄).
  2. 제목 앞의 글은 앞 구간에 이어 붙여, 구간이 쪽 중간에서 바뀌어도 내용이 섞이지 않게 함.
  3. 작은 단위를 앞에서부터 모아 목표 크기(전체 ÷ `max_sections`, 최소 `min_chars`)를 넘으면 다음 제목에서 끊는다. 너무 작은 꼬리는 앞 구간에 붙임.
  4. 제목이 없거나 한 덩어리로만 묶이면 쪽 단위로 다시 나눔. 전체가 `min_chars` 의 2배 미만이면 나누지 않음(전체 요약만, 화면에 안내).
  - 왜 규칙 기반인가: 로컬 LLM(Gemma 4 E2B)에 목차 분석을 맡기면 결과가 흔들리고 호출이 하나 더 늘어남. 제목 블록은 이미 추출 단계에서 얻음.
- 요약: 구간마다 `{title, summary, key_points[]}` JSON (구간이 `chunk_chars` 보다 길면 조각 메모 후 구간 요약) → 구간 요약을 합쳐 기존 최종 프롬프트로
  개요·핵심 내용·키워드. 즉 기존 6,000자 map-reduce 의 '조각 메모' 자리를 '구간 요약' 이 대신한다. 키워드 쪽 위치 계산은 그대로.
- 비용: LLM 호출 = 구간 수 + 1 (최대 8 + 1). 화면 제한 시간도 구간별이면 늘림. 설정 `summary.sections.{min_chars, max_sections, key_points}`.
- 저장: `summaries.mode`, `summaries.sections JSONB` (schema.sql ALTER 자동 적용, 기존 행은 default·`[]`). ~~다시 요약하면 방식째 덮어씀~~ → v0.22 부터 방식마다 따로 보관 (D22).
- 표시: 요약 화면에 '구간별 요약' (제목 · 쪽 범위 · 2~3문장 · 요점), .txt/.pdf 다운로드에도 포함.

### D20. 화면 단순화: 로컬 모델만 · 그림 속 글자 항상 읽기 · 넓은 화면 (2026-12-01 사용자 결정)
- **ChatGPT 제거**: 요약 모델 선택(로컬/ChatGPT)과 OpenAI 경로를 없앰 — 화면 선택지, MSG-07 안내, `OPENAI_API_KEY`, config `ai.llm.openai`,
  LocalAI 의 키 확인. IF-02 `llm` 은 `local`(`ollama` 별칭)만 받고 `openai` 는 422. 설정에 다른 LLM 이 남아 있어도 `local` 만 읽음.
  DB `summaries.llm` 제약은 이전 저장분(`openai`) 호환을 위해 그대로 두고, 화면은 이전 요약을 'ChatGPT' 로 표시만 함.
  bench 의 `openai` 백엔드(이미 떠 있는 OpenAI 호환 서버용)는 모델 비교 도구라 유지.
- **그림 속 글자 읽기 기본 켬**: 체크박스 제거, `extract.image_ocr.enabled: true` (코드 기본값도 true). 그래프가 많은 문서는 느려질 수 있음.
  화면은 `image_ocr` 를 보내지 않고 서버 기본값을 따름. API 로는 `image_ocr=false` 로 끌 수 있음.
- **구간별 요약 페이지 넘김**: 구간을 통째로 나열하지 않고 1·2·3… 번호와 ‹ › 로 한 구간씩 카드로 보여 줌 (번호에 마우스를 올리면 제목·쪽 범위).
- **넓은 화면**: `.app` 최대 폭(1320px) 제거, 좌우 여백 `clamp(12px, 1.5vw, 28px)`. 미리보기 칸은 직접 조절하지 않았으면 작업 영역 폭의 30%
  (최소 380px) — 큰 모니터에서 미리보기도 커짐. 직접 끌어 조절하면 그 폭을 저장, 막대 더블클릭이면 다시 자동.
- **결과 후 다시 요약**: 결과가 나오면 요약하기는 비활성이지만, 요약 방식을 결과와 다르게 바꾸면 다시 활성 → 같은 문서를 업로드 없이 IF-02 만 다시 호출
  (D9 의 '업로드가 끝났으면 요약만 재호출' 과 같은 경로). ~~다시 요약하면 이전 결과는 덮어씀 (summaries 문서당 1건).~~ → v0.22: 다른 방식 결과는 남고, 이미 저장된 방식으로 바꾸면 다시 요약 없이 그 결과를 보여 줌 (D22).
### D21. Office(docx/xlsx/pptx·doc/xls/ppt)는 LibreOffice 로 PDF 변환해 기존 경로로 처리 (2026-12-01, sub-office-to-pdf 통합)
- D13(HWP)과 같은 구조: 업로드 검증 → `office.to_pdf` (soffice `--headless --convert-to pdf`, 변환마다 임시 사용자 프로필) → PDF 추출 경로.
  변환 실패·시간 초과(`office.timeout_s`, 기본 180초)는 MSG-03. 원본 + 변환본 사이드카 `<uuid>.pdf`, DB `file_type='office'` (schema.sql 제약 자동 갱신).
- 검증: 서명(ZIP / OLE) + ZIP 안 핵심 부품(`word/document.xml`·`xl/workbook.xml`·`ppt/presentation.xml`)으로 확장자와 내용이 맞는지 확인.
- 변환기 탐색: `office.bin` → `OFFICE_BIN` → `LIBREOFFICE_BIN`/`SOFFICE_BIN` → PATH → macOS 앱 경로. `/api/config.office` 로 준비 여부를 알려
  변환기 없는 PC 에서는 선택 즉시 안내(`OFFICE_UNAVAILABLE`), 모델 목록 패널에 'Office 변환' 행.
- **글꼴 통일 (한글 깨짐 방지)**: 변환 전에 OOXML 안의 모든 글꼴 이름(w:rFonts, DrawingML typeface, xlsx name/rFont)을
  `office.fonts` 후보 중 설치된 첫 번째로 바꾸고(테마 참조 제거, 기호 글꼴 유지), 그 글꼴 파일을 임시 프로필 `user/fonts` 에 링크한다.
  이유: 없는 글꼴은 한글 없는 번들 글꼴로 대체되고, headless LibreOffice 는 시스템 글꼴을 못 보는 경우가 있음(macOS 실측).
  문서 원래 글꼴 모양은 포기하고 '어느 PC 에서나 한글이 보이는 것'을 택함 (사용자 결정). 구형 doc/xls/ppt 는 OOXML 로 한 번 바꾼 뒤 적용.
- **설치는 앱 밖**: 백엔드는 시작할 때 soffice 를 확인만 하고, 없으면 경고 로그만 남긴 채 시작한다(Office 만 비활성).
  설치는 `cd backend && uv run python -m scripts.setup_office` 로 사람이 한 번 실행(macOS brew cask, Linux `sudo -n` apt/dnf, Windows winget).
  예전에는 lifespan 에서 자동 설치해 서버 시작이 최대 20분 멈출 수 있었음 → 구조 정리로 분리. soffice 탐색 로직은 `services/extract/inputs/office.py` 한 곳.
- **표 탐색 격리**: PyMuPDF `find_tables()` 가 LibreOffice 변환본 일부에서 세그폴트를 냄(실측) → 벡터 선이 있는 쪽만 자식 프로세스
  (`services/extract/text/_tables_child.py`)에서 실행, 죽거나 60초 넘으면 표 없이 진행. 모든 PDF 에 적용되므로 선이 있는 쪽마다 프로세스 1개 + PDF 전체 직렬화 비용이 생김
  (큰 문서 추출 시간 실측 필요).
### D22. 요약 결과는 방식(기본·구간별)마다 따로 보관, 결과별 삭제 (2026-12-02 사용자 요청)
- 문제: 문서당 요약 1건이라 방식을 바꿔 다시 요약하면 이전 방식의 결과(와 키워드)가 덮어써짐.
- 저장: `summaries` 기본키 `(document_id, mode)`, `keywords` 기본키 `(document_id, mode, idx)` — 같은 방식으로 다시 요약할 때만 그 방식을 교체.
  이전 DB 는 시작할 때 schema.sql 이 바꿈 (기본키가 아직 `(document_id)` 일 때만): 기존 키워드에 그 문서 요약의 방식을 붙여 결과를 잃지 않음.
- 조회: IF-04·IF-05 에 `?mode=` (생략하면 가장 최근 결과), IF-04 응답 `modes` = 저장된 방식들. 유사 문서 검색의 키워드는 문서의 가장 최근 결과 기준.
- 목록(IF-03): 행 = 요약 결과(문서 × 방식), 요약 전 문서는 `mode=null` 한 행. 검색어는 문서명 또는 그 결과의 키워드·분류.
  **같은 업로드의 결과끼리 붙여** 정렬(문서의 가장 최근 활동 순 → 그 안에서 최근 결과 순) — 같은 파일을 여러 번 올리면 문서가 따로라
  이름만으로는 구분이 안 되므로, 화면은 업로드 시각 열과 '└ 같은 업로드' 표시로 묶는다. 행에 `result_count`·`doc_modes`(삭제 확인 문구용).
- 화면: 결과에서 요약 방식 라디오를 이미 저장된 방식으로 바꾸면 다시 요약하지 않고 그 결과를 불러옴. 저장 안 된 방식이면 요약하기가 켜짐 (D20 다시 요약).
- 삭제: `DELETE /api/documents/{id}?mode=` — 그 결과(요약·키워드)만 지우고, **문서의 마지막 결과면 문서까지** (원문·색인 CASCADE +
  업로드 원본·HWP/Office 변환 PDF 파일). `mode` 생략 = 문서 전체 (요약 전 문서). 파일은 업로드 폴더 안의 것만 지우고, 실패해도 DB 삭제는 유지.
  목록에서 확인 창 → 업로드 시각과 함께, 남는 결과(이 업로드에 '기본' 결과가 남음) 또는 '업로드한 파일도 함께 지워짐 · 같은 이름의 다른 업로드는 영향 없음' 안내.
  보고 있던 결과를 지우면 요약하기 첫 화면으로.
- 이유: 용량 관리(사용자 요청) — 결과가 하나도 없는 문서의 파일·원문·임베딩을 남겨 둘 이유가 없음. 결과가 남아 있으면 원문이 필요하므로 유지.
### D23. 유사 검색 색인 실패를 막고 화면에 드러낸다 (2026-12-02, 분석 보고서 기반)
- 원인: 청크는 글자 수(800자), 임베딩 서버 한도는 토큰 수(기본 `-ub 512`). 인코더 임베딩은 입력 하나를 한 번에 처리해야 해서 넘치면 거절.
  → 임베딩 서버만 `-ub 2048 -b 2048` (설정 `ai.embedding.args`). 청크 크기를 줄이지 않은 이유: 검색 품질·기존 색인과의 일관성.
- 안전망: 묶음 실패 → 하나씩, '너무 길다' → 경계에서 반으로 나눠 재귀(최소 40자, 깊이 8). 한 청크 때문에 문서 전체가 빠지지 않게.
  모델 없음(AIUnavailable)·시간 초과는 재시도하지 않음. 응답 개수·차원 오류(v0.25)도 즉시 실패.
- 상태: 문서 단위로 `index_status`·`index_error` 기록, 화면 상태는 '현재 임베딩 모델 청크 유무' 와 합쳐 판단
  (모델을 바꾸면 예전 ok 문서도 missing 으로 보임 → 다시 색인 대상). 요약 전 문서는 색인 대상 아님(상태 없음).
- 다시 색인은 문서별·전체 모두 가능하고, 전체는 하나가 실패해도 계속(실패 목록 반환). 색인 실패 오류(`INDEX_FAILED`)는 요약 실패(MSG-04)와 분리.

### D24. 요약 작업 큐 + WebSocket 실시간 상태 (2026-12-02 사용자 요청, sud-ws — main 의 D23 과 번호가 겹쳐 병합 때 D24 로)
- 문제: IF-02 동기 호출은 동시 요청이 모델 lock 에서 대기만 하고, 대기열도 진행중 확인도 없었다.
- 추가: `POST /api/jobs`(등록 후 즉시 반환) → 메모리 FIFO + 단일 워커가 `summarize()` 순차 실행 → `GET /api/jobs`(디버그·확인용),
  `GET /api/jobs/{id}`, `GET /api/documents/{id}/active-job`(이어보기).
- 실시간은 WS 우선·폴링 뼈대: `WS /api/ws/jobs` — 작업 상태가 바뀔 때만 전송 (v0.29: `jobs.subscribe` 알림을 기다림, 0.1초로 묶음, 변화가 없으면 서버는 아무것도 만들지 않음). 구독 메시지 `watch: all`.
  화면은 같은 출처(Vite 프록시 `ws: true`)로 붙고, 프록시를 거치지 않으려면 `VITE_WS_URL` 로 덮어쓴다.
  헤더 알약·이어보기·완료 대기는 WS 스냅샷으로 받되, WS 무응답 3초 이상이면 `GET /api/jobs` 2초 폴링이 메꾼다 (일부 브라우저에서 WS가 안 붙는 문제 대응).
- 업로드도 작업이다: IF-01 시작 시 `uploading` 작업 등록 → 추출 진행률을 기록(`extracting`) → 끝나면 문서 연결(`extracted`).
  요약 요청은 `extracted` 작업을 이어받아(`adopt`) `queued` 로 보내고,
  이미 돌고 있는 같은 문서·방식이 있으면 그걸 재사용한다 (중복 요약 방지).
  추출은 한 번에 하나씩만 돌린다 (뒤에 온 업로드는 `waiting`).
  **구조 (v0.29)**: 워커 스레드 1개가 FIFO 큐 1개에서 추출·요약·동기 IF-02 를 차례로 실행한다 (`jobs.submit` / `run_extract` / `run_exclusive`).
  '겹치지 않음'과 순서는 판정 코드 대신 구조가 보장하며, IF-01·동기 IF-02 는 큐에 넣고 끝나기를 기다려 응답 형식은 그대로다.
  알약·문서 목록 행은 같은 WS 스냅샷으로 진행중(업로드·추출·대기·실행)을 보여준다 (행은 자기 방식 우선, 프론트 예측 없음).
  문서 미연결 업로드는 목록 상단 별도 섹션에 뜬다 (클릭하면 따라가서 연결되면 연다).
  기존 동기 `POST /documents/{id}/summary` 는 유지 (호환·테스트용), 화면은 작업 경로만 쓴다.
- 진행률: `summarize(..., on_progress)` 콜백이 구간별 `section/sections` 를 작업에 기록, WS 로 화면 `Processing` 에 표시. WS 끊김 대비 폴백 폴링(`api.job`, 1초).
- 화면: 헤더 작업 알약(진행중 1건 + 대기 N건, 클릭하면 스크롤 목록) + 문서 목록 행 실시간 배지.
  행·알약 클릭 시 진행 UI 이어보기(`followJob`, 문서 미연결이면 연결될 때까지 대기 후 열기) 후 완료 시 IF-04 로 결과 전환.
- 범위: 단일 uvicorn 프로세스 기준 메모리 정본 (재시작 내성은 비목표). 워커를 늘리면 DB 작업 테이블이 필요.
- **main 과 병합 (2026-12-03, v0.27)**: main 은 같은 시기에 IF-02 `?stream=1`(조각 메모·구간·최종 요약 단계 + 생성 중 JSON 조각 `delta`)을 만들었다.
  - 진행 알림 형식은 main 것으로 하나: `summarize(on_progress)` → `{"step": "note"|"section"|"final", "page", "pages", "title"?, "delta"?}`.
    알림을 받는 쪽이 실패해도 요약은 계속 (sud-ws 의 보호를 `progress` 한 곳으로).
  - 작업 워커는 그 알림을 작업 progress 로 기록하고, final 의 `delta` 는 `progress.draft` 에 이어 붙임 (delta 없는 final = 다시 시도 → 비움, 최대 2만 자)
    → WS 스냅샷으로 화면 `Processing` 의 단계 문구·생성 중 미리보기(main 의 DraftView)가 작업 경로에서도 동작. 목록 배지는 '요약중 2/5구간'·'최종 요약 작성중'.
  - 화면의 요약 요청은 작업 경로(`POST /api/jobs`)만. `POST /documents/{id}/summary`(+`?stream=1`)는 API 로 유지하며 파이프라인 점유·색인 직렬(sud-ws)을 같이 적용.
  - 업로드는 main 의 공용 스트림 함수(`_stream_events`)에 sud-ws 작업 추적(진행 기록·문서 연결·실패 표시)을 얹음 (스트리밍·일반 모두).
  - ~~알려진 제약: 화면의 WS 주소가 `:8000` 고정~~ → v0.29 에서 같은 출처(프록시 경유)로 바꿔 백엔드 포트와 무관.
- **처리 중 화면 정책 (2026-12-03, v0.28 사용자 결정)**: 대기열이 있으므로 처리 중에도 홈·파일 첨부를 막지 않는다 — 화면만 떠나고 작업은 서버에서 계속
  (화면 정의서 SCR-02 의 '처리 중 잠금' 과 다름). 잠그는 것은 지금 돌고 있는 문서의 요약 방식·시작하기뿐.
  화면 주인 판단은 `savedRequest`(실행 번호)로만 — 업로드 진행 콜백도 자기 실행일 때만 화면을 바꾼다. 목록 클릭은 문서 번호로만 판단(파일 이름 비교 금지).

### D25. 설정은 한 번만 검증하고, 라우터는 앱에 붙은 설정을 주입받는다 (2026-12-04)
- 문제: `config.settings(cfg)` 가 호출마다 pydantic 검증을 다시 돌렸고(요청 경로 포함), 라우터가 전역 `config.get()` 을 직접 읽었다.
- 검증: 활성 설정(`config.get()`/`set_active` 로 둔 dict)은 처음 한 번만 검증해 같은 `Settings` 를 돌려준다 (`config._parsed`, dict 객체 동일성으로 판단 —
  활성 dict 를 직접 바꾸지 말고 `set_active` 로 교체). 활성이 아닌 dict(테스트가 넘기는 일부 항목만 있는 dict)는 예전처럼 부를 때마다 검증.
  잘못된 값은 캐시하지 않고 계속 알린다 (시작 단계의 `create_app` 이 로그 남기고 중단).
- 주입: `create_app` 이 `app.state.cfg` 를 붙이고(`app.state.ai` 는 lifespan), 라우터는 `deps.get_cfg`·`get_ai`·`get_settings` 를 `Depends` 로 받는다.
  작업 워커는 작업을 만든 요청의 `cfg` 를 레코드에 들고 쓴다 (`jobs.create_job/adopt(cfg=)`, 없으면 `config.get()` 폴백).
- 유지: 서비스 함수는 `cfg: dict` 시그니처 그대로 (settings.py 머리말의 이유). 전역 `db._pool`·`jobs._jobs`·import 시점 `app = create_app()` 도
  이번엔 그대로 — `uvicorn app.main:app` 실행 방식과 테스트 구조가 걸려 있어 따로 결정한다.

### D26. 스키마는 번호 붙은 마이그레이션 + 버전 테이블로 (2026-12-04)
- 문제: 시작할 때마다 `schema.sql` 통째를 다시 실행했고, 그 안에 `ALTER ... IF NOT EXISTS`·조건부 `DO $$` 블록(file_type CHECK 교체 ×2, 기본키 교체)이 쌓여
  '지금 DB 가 어느 버전인지' 알 수 없었다. 적용된 스크립트를 고쳐도 조용히 반영돼 이력도 흐려졌다.
- 구조: `backend/migrations/NNN_이름.sql` 을 번호순으로 **한 번씩** 적용 (`app/migrations.py`, `db.init` 이 호출), 기록은 `schema_version(version, name, checksum, applied_at)`.
  파일마다 한 트랜잭션 (실패하면 그 파일은 반영 안 됨), 어드바이저리 락으로 동시에 시작해도 한 번만. 번호는 1 부터 빠짐없이, 이름 형식(`NNN_소문자_이름.sql`)이 틀리면 거부
  (`.SQL` 처럼 오타 난 파일이 조용히 무시되지 않게 확장자를 대소문자 무관 검사).
- **기준선**: 예전 `schema.sql` 을 그대로 `001_baseline.sql` 로 옮겼다 (여러 번 실행해도 안전하게 쓰인 스크립트). 새 DB 도, 버전 기록이 없는 기존 DB(v0.05~v0.28 에서 만든 것)도
  이 파일로 현재 스키마가 되므로 '옛 DB 가 몇 번인지' 추측하는 코드가 없다. 과거 이력을 여러 파일로 쪼개지 않은 이유: 새 DB 의 CREATE 문이 이미 최종형이라 쪼개면
  새 DB 와 옛 DB 의 결과가 갈릴 수 있고, 운영 데이터가 걸려 있다. 새 변경부터 002 로 쌓는다 (새 파일은 한 번만 실행되므로 `IF NOT EXISTS`·`DO` 블록이 필요 없다).
- 안전장치: 이미 적용한 파일의 체크섬(줄바꿈 CRLF/LF 무시 — Windows 의 git 변환 대응)이 바뀌면 시작을 거부하고 새 번호 파일을 추가하라고 안내.
  DB 가 코드보다 새 버전이면(옛 앱으로 되돌린 경우) 경고만 하고 계속.
- 달라지는 점: 예전엔 시작할 때마다 스키마가 스스로 복구됐지만(수동으로 지운 테이블도 다시 생김), 이제는 '적용됨' 기록이 있으면 다시 만들지 않는다.
  손으로 스키마를 바꿨다면 `schema_version` 에서 해당 행을 지우거나 새 마이그레이션으로 맞춘다.
- 검증: 운영 DB 를 읽기 전용 덤프로 복제해 버전 테이블을 지운 뒤 적용 — 기준선 1회 적용, 2회째 무동작, 행 수(documents 30·pages 242·summaries 31·keywords 208·chunks 294)·데이터 지문 동일, 스키마는 버전 테이블 외 변화 없음.

### D25. 문서 질문하기 — 한 문서 대상, 대화 미저장 (2026-12-04 사용자 결정, ADR 0006)
- `POST /api/documents/{id}/ask` `{question, history(최근 2턴)}` → `{answer, citations[{page_no, excerpt}], mode: full|retrieved|partial, note}`. `?stream=1` 이면 NDJSON(`{step:'answer', page:0, pages:0, delta}` … 마지막 `{done, result}`).
- 짧은 문서(`ask.full_text_chars` 이하)는 전문, 긴 문서는 `chunks` 를 `(document_id, model)` 로 읽어 numpy 코사인 상위 `ask.top_k`. 색인 없음 → 즉시 색인, 실패 → 앞부분만(`partial`).
- 계산은 `execution` 의 `ask` 연산(자식 프로세스), 요청은 `jobs.run_exclusive` 로 작업 큐 FIFO 에 들어간다 — 요약이 돌고 있으면 그 뒤에서 기다린다.
- DB 스키마 변경 없음. 대화는 화면 상태이며 서버가 저장하지 않는다.

## 측정 결과 — llama.cpp (M1 Pro 16GB, llama.cpp build 12774, 합성 샘플)

| 태스크 | 모델 | 정확도 | 속도 | 필요 GPU 메모리 / RAM |
|---|---|---|---|---|
| OCR | Gemma 4 E2B UD-Q4_K_XL + mmproj F16 (think off) | CER 0.0% PNG / 0.35% PDF / 2.1% 스캔본 | 6.8~7.3 s/page | ~2,616MB (가중치 1,481 + KV 78 + 연산 284 + 비전 940) / 1,881MB |
| 임베딩 | bge-m3 Q8_0 | Recall@1 1.0 | 로딩 2.2s | 326MB / 312MB |
| 요약 | Gemma 4 E2B (think off) | 키워드 6/6 | 총 3.7s, 첫 토큰 0.3s | ~1,676MB / 1,881MB |
| 요약 | Gemma 4 E2B (thinking on) | 키워드 6/6 | 총 18.1s, 첫 토큰 14.6s (thinking 2,092자) | 동일 |

| OCR | **Unlimited-OCR-2 AD-Q6_K** + mmproj F16 (패치 build 11913) | **CER 0% (PDF/PNG/스캔본 모두)** | 9.3~11 s/page, 스캔본 16~18 s/page | ~3,885MB (가중치 2,443 + KV 528 + 연산 126 + 비전 787) / 203MB |
| OCR | Unlimited-OCR-2 AD-Q4_K, ctx 4096, 비전 모듈 CPU (3GB용) | CER 0% | 14~30 s/page (동시 실행 간섭 — 재측정 필요) | **~2,105MB** / 982MB |

- Unlimited-OCR-2 는 출력에 레이아웃(`<BLOCK>종류[좌표]<FORK>`)을 포함 → 서비스에서 '추출 텍스트 보여주기'에 쓰려면 태그 제거 필요(벤치의 `normalize_ocr` 참고). 좌표는 원본↔텍스트 하이라이트에 활용 가능.
- Q6_K 기본 설정은 GTX 1060 3GB 초과. 3GB용 설정(Q4_K + ctx 4096 + `--no-mmproj-offload`)은 GPU ~2.1GB 로 들어감 — 비전 인코딩이 CPU 라 느려짐.
- Gemma 4 E2B 는 per-layer embedding(~1.8GB)을 **시스템 RAM** 쪽에 두므로, 파일 크기(3GB)보다 VRAM 요구가 작다
  → 텍스트 전용은 GTX 1060 3GB 에 들어갈 가능성 높음, 비전 포함(~2.6GB)은 빠듯. 실측 필요 (DEV_PLAN 1-4).
- 정확도 수치는 Ollama 측정과 동일 (같은 GGUF 가중치).

## 1차 측정 결과 — Ollama (M1 Pro 16GB, Ollama 0.40.16, 2회 평균, 합성 샘플)

| 태스크 | 모델 | 정확도 | 속도 | 서버 RSS 피크 |
|---|---|---|---|---|
| OCR | Gemma 4 E2B (vision, think off) | CER 0.0%(깨끗한 PNG) / 0.4%(PDF 2p) / 2.1%(스캔본) | 5.3~6.8 s/page | ~2.6 GB |
| 임베딩 | bge-m3 | Recall@1 1.0, MRR 1.0 (12질의/12문단) | 단건 20ms, 42 문서/s | ~1.3 GB |
| 요약 | Gemma 4 E2B (think off) | 키워드 6/6, 한국어 94% | 총 5.6s, 첫 토큰 2.3s | ~2.6 GB |
| 요약 | Gemma 4 E2B (thinking) | 키워드 6/6, 한국어 96% | 총 18.6s, 첫 토큰 14.8s | ~2.6 GB |
| 요약 | qwen3:1.7b (비교군) | 키워드 0.92, 한국어 94% | 총 3.9s | ~2.1 GB |

**해석 주의**: 합성 샘플은 쉬워서 정확도가 포화됨 → 실제 문서 테스트셋 필요(DEV_PLAN 1-5).
GTX 1060 3GB: Gemma(~2.6GB)와 bge-m3(~1.3GB)를 동시에 VRAM 에 올릴 수 없을 가능성이 큼 → 실측 필요(DEV_PLAN 1-4).
