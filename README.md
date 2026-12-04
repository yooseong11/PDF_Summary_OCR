# Dr.Doc (똑똑) — 문서 요약 도구

> 프로그램 이름: 영어 **Dr.Doc**, 한국어 **똑똑** (2026-12-02 확정). 과제 문서상 이름은 'PDF Brief AI 시스템'.

PDF·이미지 문서를 올리면 **로컬 AI 모델**로 텍스트를 추출(스캔본은 OCR)하고, 핵심 키워드를 분류해 요약합니다.
요약 결과는 저장되어 문서명·키워드·유사 문서로 다시 찾을 수 있고, .txt/.pdf 로 내려받을 수 있습니다.

| 폴더 | 내용 |
|---|---|
| `frontend/` | 화면 (React + TypeScript + Vite, Axios) — http://localhost:3000 |
| `backend/` | API 서버 (Python FastAPI) — http://localhost:8000 |
| DB | PostgreSQL 16 + pgvector (Docker 컨테이너 `pdfbrief-db`, 127.0.0.1:5432) |
| `bench/` | 모델 선정용 테스트 도구 — 사용법은 [BENCH_GUIDE.md](BENCH_GUIDE.md) |
| `docs/` | 요구사항·설계 문서 (PRD, ARCHITECTURE, DEV_PLAN, 요구사항 정의서·화면 정의서 PDF) |

---

## 1. 설치 (처음 한 번)

| 필요한 것 | 설치 |
|---|---|
| **uv** (파이썬 실행 도구) | Mac: `curl -LsSf https://astral.sh/uv/install.sh \| sh` · Windows: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 \| iex"` |
| **Node.js 20 이상** | https://nodejs.org (LTS) |
| **llama.cpp** (모델 실행 엔진) | Mac: `brew install llama.cpp` · Windows: [BENCH_GUIDE.md 1-3](BENCH_GUIDE.md#1-3-llamacpp-설치-모델-실행-엔진) |
| **Docker Desktop** (DB 실행) | https://www.docker.com/products/docker-desktop |

```bash
git clone https://github.com/TheDaolDNC-Internship-7th/PDF_Summary_OCR.git
cd PDF_Summary_OCR

cd backend && uv sync && cd ..          # 백엔드 라이브러리
cd frontend && npm install && cd ..     # 프론트 라이브러리
```

### DB 만들기 (PostgreSQL 16 + pgvector)

`<비밀번호>` 는 직접 정하고 문서·메신저에 적지 마세요. 포트는 이 PC 에서만 접속되도록 127.0.0.1 에만 엽니다.

```bash
docker run -d --name pdfbrief-db --restart unless-stopped \
  -e POSTGRES_USER=pdfbrief -e POSTGRES_PASSWORD=<비밀번호> -e POSTGRES_DB=pdfbrief \
  -p 127.0.0.1:5432:5432 -v pdfbrief-pgdata:/var/lib/postgresql/data pgvector/pgvector:pg16

docker exec pdfbrief-db pg_isready -U pdfbrief                       # "accepting connections" 이면 정상
docker exec pdfbrief-db createdb -U pdfbrief pdfbrief_test           # 테스트 전용 DB (pytest 용, 선택)
```

> Windows PowerShell 은 줄 끝의 `\` 대신 `` ` `` (백틱)을 씁니다.
>
> **`port is already allocated` / `address already in use` 오류**: 이 PC 에 PostgreSQL 이 이미 설치돼 5432 를 쓰는 경우입니다.
> `docker rm pdfbrief-db` 로 실패한 컨테이너를 지우고 `-p 127.0.0.1:5434:5432` 처럼 앞쪽 포트만 바꿔 다시 만든 뒤,
> `.env` 의 `DATABASE_URL` 포트도 같은 번호(`…@127.0.0.1:5434/pdfbrief`)로 적으세요. 다른 설정은 그대로입니다.

`backend/.env.example` 을 `backend/.env` 로 복사하고 `DATABASE_URL` 의 `<비밀번호>` 를 바꿉니다.
테이블은 **백엔드가 시작할 때 자동으로 만들어지고 갱신됩니다** (`backend/migrations/NNN_이름.sql` 을 번호순으로 한 번씩 적용, 적용 기록은 `schema_version` 테이블).
백엔드를 띄우지 않고 스키마만 맞추려면 `cd backend && uv run python -m app.migrations`.
스키마를 바꾸려면 이미 적용한 파일을 고치지 말고 `002_이름.sql` 처럼 **새 번호 파일을 추가**하세요 (적용된 파일이 바뀌면 백엔드가 시작을 거부합니다).

**이전 버전(SQLite)에서 쓰던 데이터가 있으면** 한 번 옮깁니다 (`backend/data/pdfbrief.db` → PostgreSQL, 문서 ID 유지, 여러 번 실행해도 안전):

```bash
cd backend && uv run python -m scripts.migrate_sqlite
```

### HWP 변환기 (한글 파일을 받으려면)

한글(.hwp/.hwpx)은 오픈소스 변환기 **rhwp** 로 PDF 로 바꾼 뒤 처리합니다. 이 PC 용 실행 파일을 `backend/bin/` 에 받습니다 (git 미포함).

```bash
cd backend
uv run python scripts/hwp_cli.py fetch     # 이 OS 용 릴리스를 받고 sha256 확인
uv run python scripts/hwp_cli.py check     # 바이너리·버전 확인
```

변환기가 없으면 화면에서 한글 파일을 고르는 즉시 안내가 나오고, 다른 형식은 그대로 쓸 수 있습니다.

### Office 변환기 (Word·Excel·PowerPoint 파일을 받으려면)

.docx/.xlsx/.pptx (구형 .doc/.xls/.ppt 포함)는 **LibreOffice** 로 PDF 로 바꾼 뒤 한글 파일과 같은 방식으로 처리합니다.

- 백엔드는 LibreOffice(`soffice`)를 **자동으로 설치하지 않습니다.** 없으면 시작 로그에 경고만 남고 서버는 정상 시작하며
  Office 형식만 막힙니다 (화면에서 고르는 즉시 안내, 모델 목록 패널에 'Office 변환' 상태).
- 설치·확인은 한 번만 직접 실행합니다: `cd backend && uv run python -m scripts.setup_office` — macOS `brew install --cask libreoffice`,
  Linux `sudo -n apt-get/dnf` (비밀번호 없는 sudo 필요), Windows `winget`. 수백 MB 라 오래 걸릴 수 있습니다.
- 경로 지정: `config.yaml` `office.bin` 또는 환경변수 `OFFICE_BIN` (`LIBREOFFICE_BIN`). 변환 제한 시간 `office.timeout_s` (기본 180초)
- 한글 깨짐 방지: 변환 전에 문서의 모든 글꼴을 이 PC 의 보편 한글 글꼴 하나로 바꿉니다 (`office.fonts` 중 설치된 첫 번째 —
  Windows 맑은 고딕, macOS Apple SD Gothic Neo). Linux 는 `fonts-nanum` 또는 `fonts-noto-cjk` 를 설치하세요.
  그래서 변환 미리보기는 원본과 글꼴 모양·쪽 나눔이 조금 다를 수 있습니다.

### 모델 파일 받기 (약 7GB)

```bash
cd backend
uv run python -m scripts.models_cli status    # 모델별 준비 상태
uv run python -m scripts.models_cli pull      # 없는 모델 다운로드 (Hugging Face)
```

- 모델 목록은 `backend/config.yaml` 에 있습니다 (NFR-10: 코드 수정 없이 교체).
- **OCR 1순위 Unlimited-OCR-2 는 전용 빌드가 필요**합니다 → [BENCH_GUIDE.md 4-4](BENCH_GUIDE.md#4-4-패치-빌드가-필요한-모델-unlimited-ocr-2).
  빌드가 없으면 자동으로 다음 후보(Gemma 4 E2B 비전)를 씁니다.
- **그림 읽기 모델 Surya 2.5** (약 800MB): OCR 이 비워 둔 그래프·표·인포그래픽 조각을 읽습니다. 일반 llama-server 로 돕니다.
  가중치 라이선스(수정 OpenRAIL-M, 매출·투자 500만 달러 미만 무료)는 배포 전 확인이 필요합니다 (ARCHITECTURE D17).
- **GPU 가 없는 PC** (요구사항 NFR-03): `backend/config.yaml` 의 `ai.llamacpp.extra_args` 를 `["-ngl", "0"]` 으로 바꾸세요.

---

## 2. 실행

Docker Desktop 과 DB 컨테이너가 켜져 있어야 합니다 (`docker start pdfbrief-db`). 그다음 터미널 두 개를 엽니다.

```bash
# 터미널 1 — 백엔드 (주소·포트는 config.yaml server, 다른 포트는 --port 8010)
cd backend
uv run python -m app

# 터미널 2 — 프론트
cd frontend
npm run dev
```

브라우저에서 **http://localhost:3000** 을 엽니다. 끝낼 때는 각 터미널에서 `Ctrl + C` (백엔드가 띄운 모델도 함께 종료).

> 처음 요약할 때는 모델을 메모리에 올리느라 수십 초가 더 걸립니다. 스캔 문서의 OCR 은 페이지당 수십 초가 걸릴 수 있습니다.
> 인포그래픽처럼 그래프가 든 쪽은 OCR 뒤 그림마다 그림 읽기 모델(Surya)이 한 번씩 더 돕니다. 처리 중 화면에 쪽·그림 진행이 표시됩니다.
> 예전 실행 방식 `uv run uvicorn app.main:app --port 8000` 도 그대로 됩니다 (http 전용).

### HTTPS 로 실행 (선택)

기본은 http 이고, 아래 설정이 없으면 예전과 완전히 똑같이 동작합니다. 켜는 방법은 환경변수(우선) 또는 `config.yaml` 의 `server.https/certfile/keyfile`.

| 환경변수 | 뜻 |
|---|---|
| `HTTPS_ENABLED` | `1` 이면 HTTPS. 비어 있거나 `0` 이면 http (비어 있으면 config.yaml 값) |
| `SSL_CERTFILE` | 인증서 PEM 경로 (상대 경로는 `backend/` 기준) |
| `SSL_KEYFILE` | 개인키 PEM 경로 |

켜져 있는데 인증서·개인키 파일이 없으면 백엔드는 **이유를 로그에 남기고 시작하지 않습니다** (DB 접속 실패와 같은 방식).
HTTPS 는 `uv run python -m app` 으로 실행해야 합니다 — `uvicorn app.main:app` 으로 직접 띄우면 조용히 http 로 뜨지 않도록 시작을 거부합니다.

**1) 로컬 개발용 인증서 만들기 — mkcert 권장**

```bash
brew install mkcert            # Windows: choco install mkcert (또는 scoop install mkcert)
mkcert -install                # 이 PC 에 '로컬 인증 기관(CA)' 을 만들고 OS·브라우저가 믿도록 등록 (처음 한 번)
mkdir -p backend/certs
mkcert -cert-file backend/certs/localhost.pem -key-file backend/certs/localhost-key.pem localhost 127.0.0.1 ::1
```

`backend/certs/`, `*.pem`, `*.key` 는 `.gitignore` 에 있어 커밋되지 않습니다. **개인키·인증서를 저장소·메신저에 올리지 마세요.**

**2) 백엔드** — `backend/.env` 에 추가하고 실행 (`.env.example` 참고)

```bash
HTTPS_ENABLED=1
SSL_CERTFILE=certs/localhost.pem
SSL_KEYFILE=certs/localhost-key.pem
```

```bash
cd backend && uv run python -m app      # 로그: listen https://127.0.0.1:8000
```

**3) 프론트** — 화면(3000)은 그대로 http 이고, 개발 서버가 `/api` 를 HTTPS 백엔드로 전달합니다.
Node 는 OS 인증서 목록을 쓰지 않아서 mkcert 인증서도 그대로는 거부합니다(화면에 '서버에 연결할 수 없습니다', 502). 둘 중 하나로 실행:

```bash
cd frontend
# 권장: mkcert 의 CA 를 Node 에 알려 줌 (인증서 검증 유지)
API_URL=https://127.0.0.1:8000 NODE_EXTRA_CA_CERTS="$(mkcert -CAROOT)/rootCA.pem" npm run dev
# 또는: 이 PC 의 로컬 개발에서만 인증서 검증을 생략
API_URL=https://127.0.0.1:8000 API_INSECURE=1 npm run dev
```

**브라우저 경고가 나오는 이유**: 브라우저는 '믿을 수 있는 인증 기관이 서명한 인증서' 만 안전하다고 봅니다.
- 직접 만든 인증서(openssl 등 자체서명)는 아무 기관도 보증하지 않으므로 "연결이 비공개로 설정되어 있지 않습니다" 경고가 납니다.
  암호화는 되지만, 접속한 서버가 진짜인지 확인할 방법이 없다는 뜻입니다.
- mkcert 는 `mkcert -install` 로 이 PC 에 로컬 인증 기관을 등록하므로 **이 PC 에서는** 경고가 나지 않습니다.
  다른 PC 에서 접속하면 그 PC 는 이 기관을 모르므로 경고가 납니다 (Firefox 는 자체 인증서 목록을 써서 `nss` 설치가 필요할 수 있음).
- `mkcert -CAROOT` 폴더의 `rootCA-key.pem` 은 이 PC 를 믿게 만드는 열쇠입니다. 절대 공유하지 마세요.
- 실제 서비스(다른 사람이 접속)는 공인 인증서(예: Let's Encrypt, 기관 인증서)를 써야 합니다.

### 모델 없이 화면만 확인 (가짜 AI 모드)

```bash
cd backend
PDFBRIEF_FAKE_AI=1 uv run python -m app          # Mac/Linux
$env:PDFBRIEF_FAKE_AI="1"; uv run python -m app   # Windows PowerShell
```

화면 상단에 '가짜 AI 모드' 표시가 나오고, 요약은 원문 문장을 잘라 만든 가짜 결과입니다.

---

## 3. 화면 (화면 정의서 SCR-01 ~ 05)

| 화면 | 기능 |
|---|---|
| 요약하기 (SCR-01) | PDF·이미지·한글(HWP/HWPX)·Office(Word·Excel·PowerPoint) — 파일 선택 버튼 또는 드래그 앤 드롭 · 본문 쪽의 그래프·캡처 글자도 항상 그림 읽기 모델로 읽음 · 요약은 로컬 모델만 · 요약 방식 **기본 / 구간별** (구간별: 원문 제목 구조로 내용 구간을 나눠 구간마다 요약 + 전체 요약, 시간이 더 걸림) · PDF 미리보기(썸네일) — 가운데 막대를 끌어 크기 조절(더블클릭: 화면 폭에 맞춘 기본 폭), 오른쪽 위 돋보기로 확대 팝업 · 큰 모니터에서도 좌우 여백 없이 가로를 다 씀 |
| 처리 중 (SCR-02) | 업로드 → 텍스트 추출(스캔본은 OCR) → 요약 단계와 경과 시간, 추출 중에는 '쪽 3/10 · 글자 인식 중', '그림 2/5' 진행 막대, 실패 시 실패한 단계부터 다시 시도 |
| 요약 결과 (SCR-03) | 개요 · 핵심 내용 · (구간별이면) 구간별 요약 — 1·2·3… 번호로 한 구간씩 (제목·쪽 범위·요약·요점) · 맺음 문단(결론, 소제목 없음), .txt/.pdf 다운로드 · 요약 방식을 바꾸면 요약하기가 다시 켜져 같은 문서를 그 방식으로 다시 요약 (업로드 없이) |
| 키워드 (SCR-04) | 분류별 색 칩, 원문·요약문 하이라이트, 칩으로 필터, 요약문 번호 → 원문 위치로 이동 · 원문은 블록별 종류 표시(제목·본문·표·그림), 표는 표로, 그림 읽기 결과는 '그림 판독' 표시 |
| 미리보기 블록 표시 | 요약 뒤 미리보기에 추출한 블록의 경계·읽기 순서 번호를 겹쳐 표시 (왼쪽 위 '블록 표시' 로 끄고 켬) |
| 모델 목록 | 화면 오른쪽 가장자리 **‹ 모델** — 지금 쓰는 OCR·그림 읽기·요약·임베딩 모델과 HWP·Office 변환기, 준비 안 된 항목은 이유 표시 (› 로 닫기) |
| 문서 목록 (SCR-05) | 문서명·키워드 검색, 유사 문서 검색(임베딩), 저장된 결과 다시 열기 · 행 = 요약 결과 (같은 문서의 **기본·구간별 결과가 따로** 남음, 같은 업로드의 결과끼리 묶어 표시 · 업로드 시각으로 같은 이름의 다른 업로드와 구분) · 결과마다 **삭제** (문서의 마지막 결과면 업로드 파일·변환 PDF·원문까지 지움) · 유사 검색에서 빠진 문서는 문서명 옆에 **'유사 검색 제외'·'색인 없음'** 표시(이유는 마우스를 올리면) + **다시 색인** |

## 4. API (요구사항 정의서 IF-01 ~ 06)

백엔드 실행 중 http://localhost:8000/docs 에서 직접 호출해 볼 수 있습니다.

| ID | 메서드 · 경로 | 설명 |
|---|---|---|
| IF-01 | `POST /api/documents` | 업로드 + 텍스트/OCR 추출 (file: multipart, `image_ocr`: 그림 속 글자도 읽기 — 생략하면 켬, `false` 로 끔). `?stream=1` 이면 진행을 NDJSON 줄(`{"page","pages","step"}`)로 보내고 마지막 줄 `{"done": true, "result" \| "error"}` |
| IF-02 | `POST /api/documents/{id}/summary` | 키워드 분류 + 요약 (`{"llm": "local", "mode": "default" \| "sections"}`, 로컬 모델만 — `ollama` 는 `local` 과 같음, `mode` 생략 시 default). `?stream=1` 이면 단계(`note`·`section`·`final`, 최종 단계는 생성 중 조각 `delta`)를 NDJSON 으로. 화면은 아래 작업 큐를 씀 |
| — | `POST /api/jobs` · `GET /api/jobs` · `GET /api/jobs/{id}` · `GET /api/documents/{id}/active-job` · `WS /api/ws/jobs` | 요약 작업 큐 (한 번에 한 파일, FIFO) — 등록·목록·상태·이어보기, WS 로 실시간 (진행 `progress.step/page/pages/title/draft`). WS 는 백엔드 `:8000` 에 직접 연결 |
| IF-03 | `GET /api/documents?q=&page=` | 문서 목록·검색 (10건 단위, 행 = 요약 결과 · `mode`·`result_count`·`doc_modes`, 같은 업로드끼리 붙여 정렬) |
| IF-04 | `GET /api/documents/{id}?mode=` | 문서 상세 (원문·그 방식의 요약·키워드 — `mode` 생략 시 가장 최근, `modes` = 저장된 방식들, 쪽마다 블록 `[{type, text, bbox, rescued}]`) |
| IF-05 | `GET /api/documents/{id}/download?format=txt\|pdf&mode=` | 요약 파일 다운로드 (`mode` 생략 시 가장 최근 결과) |
| — | `DELETE /api/documents/{id}?mode=` | 요약 결과 삭제 (마지막 결과면 문서·업로드 파일까지, `mode` 생략 = 문서 전체) |
| IF-06 | `GET /api/search/similar?q=` 또는 `?document_id=` | 유사 문서 검색 (`summarized_documents`·`failed_documents` — 검색 대상에서 빠진 문서 수) |
| — | `GET /api/config` · `GET /api/documents/{id}/file` · `POST /api/search/reindex?document_id=` | 화면 설정·모델 상태 / 원본 파일 / 유사 검색 다시 색인 (문서 하나, 생략하면 색인 없는 요약된 문서 모두 — 실패해도 다음 문서 계속) |

오류 응답은 `{"error": {"code", "msg_id", "message", "detail"}}` 형식이며, `msg_id` 는 화면 정의서의 MSG-01 ~ 05 입니다.

## 5. 테스트

```bash
cd backend && uv run pytest          # API 전 구간 (가짜 AI, 모델 불필요) — 테스트 DB 필요 ↓
cd frontend && npm test              # 키워드 하이라이트·파일 검사 단위 테스트
cd frontend && npm run e2e           # 화면 흐름 스모크 테스트 — 백엔드(가짜 AI)와 npm run dev 를 먼저 띄운 뒤, 설치된 Chrome 사용
```

- 한글 파일 흐름까지 보려면 `HWP_SAMPLE=<.hwp 파일> npm run e2e` (백엔드에 rhwp 필요). 긴 문서는 `LONG_PDF=<파일> LONG_PDF_PAGES=<쪽수>`.
- 스모크 테스트는 백엔드가 **가짜 AI 모드가 아니면 실행을 거부**합니다 (실제 모델·운영 DB 보호).
- 유사 검색 색인 상태 표시·다시 색인: `node e2e/index-status.mjs` — API 를 모킹하므로 프론트 dev 서버만 있으면 됨 (`APP_URL`).
- **실제 모델로 확인**: `APP_URL=http://localhost:3000 node e2e/real_flow.mjs <파일>` — 파일 하나를 올려 요약·키워드까지 기다리고
  단계별 시간과 결과를 출력합니다. 문서가 DB 에 저장되므로 테스트 DB 로 띄운 백엔드에서 쓰는 것을 권장합니다.
- **실문서 레이아웃 벤치 (실제 모델)**: `cd backend && PDFBRIEF_LAYOUT_BENCH=1 uv run pytest tests/test_layout_bench.py -s`
  — `bench/samples_real` 9종을 추출해 기대값(포함 문구·읽기 순서·표·그래프 값)과 대조합니다. 느린 문서까지는 `PDFBRIEF_LAYOUT_FULL=1`.
  켜지 않으면 평소 `uv run pytest` 에서는 건너뜁니다. 자세히: [BENCH_GUIDE.md](BENCH_GUIDE.md), `bench/samples_real/README.md`
- 앱을 띄워 쓰는 중에 테스트하려면 다른 포트를 쓰세요: 백엔드 `--port 8010`, 프론트는 개발 서버가 프로젝트당 1개라
  `npm run build && API_URL=http://127.0.0.1:8010 npx vite preview --port 3010`, 테스트는 `APP_URL=http://localhost:3010`.

백엔드 테스트는 운영 DB 와 분리된 **테스트 전용 DB** 를 씁니다. `backend/.env` 에
`PDFBRIEF_TEST_DATABASE_URL=postgresql://pdfbrief:<비밀번호>@127.0.0.1:5432/pdfbrief_test` 를 추가하세요.
이름이 `_test` 로 끝나야 하며(테스트가 데이터를 모두 지우므로 운영 DB 보호), 설정이 없으면 DB 가 필요한 테스트는 이유를 표시하고 건너뜁니다.

## 6. 저장 위치 · 로그

- DB: Docker 볼륨 `pdfbrief-pgdata` (컨테이너를 지워도 남음) · 업로드 원본: `backend/data/uploads/` — 둘 다 git 미포함, 백업 시 함께 보관
  - 백업: `docker exec pdfbrief-db pg_dump -U pdfbrief -Fc -f /tmp/pdfbrief.dump pdfbrief` → `docker cp pdfbrief-db:/tmp/pdfbrief.dump .`
- 로그: `backend/logs/app.log` (요청·오류·AI 호출 시간, NFR-08) · 모델 서버 로그: `bench/.logs/`
- 모델 파일: Hugging Face 캐시 (`~/.cache/huggingface/hub`, bench 와 공유)

## 7. 문제 해결

| 증상 | 해결 |
|---|---|
| 화면에 "서버에 연결할 수 없습니다" | 백엔드(터미널 1)가 켜져 있는지, DB 컨테이너가 켜져 있는지(`docker start pdfbrief-db`) 확인 |
| 백엔드가 시작하자마자 "PostgreSQL 에 연결할 수 없습니다" | Docker Desktop 실행 → `docker start pdfbrief-db` → `pg_isready` 확인 후 다시 시작. `DATABASE_URL 이 없습니다` 면 `backend/.env` 작성 |
| `docker run` 때 "address already in use" (5432) | 이미 설치된 PostgreSQL 이 5432 사용 중 → 위 'DB 만들기'의 포트 변경 안내 |
| "password authentication failed" / "database … does not exist" | `.env` 의 `DATABASE_URL` 계정·비밀번호·DB 이름이 `docker run` 때 값과 다름 |
| "요약에 실패했습니다" | `backend/logs/app.log` 마지막 줄 확인. 모델 미설치면 `uv run python -m scripts.models_cli status` |
| 첫 요약이 매우 느림 / 시간 초과 | 모델 로딩 시간. `backend/config.yaml` 의 `ai.timeout_s` 를 늘리거나, `ai.llamacpp.max_loaded` 를 2~3 으로 올려 모델 전환을 줄이기 (RAM 16GB 이상) |
| 메모리 부족으로 모델이 안 뜸 | 더 작은 양자화 모델로 교체 (BENCH_GUIDE.md 4장) 또는 `ai.llamacpp.ctx` 를 4096 으로 |
