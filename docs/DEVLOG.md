# DEVLOG.md

> 버전 규칙 (2026-12-02): 커밋은 두 자리 `vX.XX` (minor 를 1씩), 릴리스 태그는 세 자리 `vX.Y.Z`.
> 릴리스: **v1.0.0** = 커밋 `3977ab9` (v0.20) — 공식 첫 릴리스.
> 프로그램 이름: 영어 **Dr.Doc**, 한국어 **똑똑** (2026-12-02 확정, 과제 문서상 이름 'PDF Brief AI 시스템').

## (예정) — 2026-12-04 · 문서 상세 '질문하기' 탭 (한 문서 대상 RAG 질의응답)
- 사용자 결정: **열린 문서 하나만 대상**, **대화는 DB에 저장하지 않음**(화면에 열어 둔 동안만 유지, 스키마 변경 없음). ADR 0006
- 백엔드: `POST /api/documents/{id}/ask` (`?stream=1` 이면 답변 조각 NDJSON). `services/ask.py` — 짧은 문서는 전문, 긴 문서는 청크를 기본키로 읽어 numpy 코사인 순위
  (HNSW + 문서 필터의 결과 누락을 피함). 색인이 없으면 그 자리에서 색인, 실패하면 앞부분만 참고(`partial`)하고 안내. 근거 쪽은 서버가 결정
- `execution` 에 `ask` 연산 추가(자식 프로세스에서 질문 임베딩 + 답변 생성), 작업 큐 워커·`using_document` 로 보호. `ask:` 설정 섹션(`full_text_chars`·`top_k`·`history_turns`)
- 근거는 **쪽 + 원문 블록**까지 (`citations[].block_index`): 칩을 누르면 미리보기가 그 쪽으로 넘어가 블록을 강조하고, 원문 탭이 열려 그 블록으로 스크롤·잠깐 강조(`block-landed`). 거절 답변에는 근거 없음. 이전 대화는 400자로 잘라 근거 예산에서 빼서 컨텍스트 초과를 막음
- 프론트: `AskPanel` 탭(말풍선·생성 중 표시·멈추기·근거 칩). `SimilarDocuments` 처럼 계속 마운트해 탭을 오가도 대화 유지, 문서가 바뀌면 초기화
- 테스트: pytest +15 (전체 351 통과, 9 건너뜀), vitest +5 (전체 59). 가짜 AI 격리 환경(테스트 DB·별도 포트)에서 화면 흐름 9항목 통과(원문 블록 이동 포함)
- 남은 것(사용자 확인): 실제 모델 답변 품질·지연(긴 문서는 질문마다 임베딩 모델 → 요약 모델 전환이 생길 수 있음, `max_loaded` 조정 검토)
- 알려진 문제(이번 변경과 무관): `frontend/e2e/smoke.mjs` 는 업로드 화면 변경 뒤 파일 선택 단계에서 이미 실패한다. 질문하기 단계는 추가했으나 이 스모크 안에서는 실행해 보지 못했다

## v0.28 (예정) — 2026-12-03 · 처리 중 화면 버그 2건: 같은 이름 예전 결과가 진행 화면으로 바뀜 · 처리 중 홈·파일 첨부 막힘
- #1 같은 이름 파일을 올리는 중에 목록에서 예전 결과(같은 이름)를 누르면 예전 결과 대신 새 업로드의 진행 화면이 뜸
  - 원인: `App.openSaved` 의 '같은 이름 파일을 올리는·추출하는 중이면 요약하기 화면으로' 가드가 **파일 이름만** 비교
  - 수정: 가드 제거 — 목록 클릭은 문서 번호로만 판단(그 문서의 진행 작업이면 이어보기, 아니면 저장 결과).
    올리는 중인 새 문서는 아직 문서 번호가 없어 목록에서는 작업 행으로만 열린다
- #2 요약이 돌고 있는 화면에서는 홈·파일 첨부가 막힘 (결과 화면에서는 가능) — 대기열이 있으니 처리 중에도 가능해야 함
  - 수정: 처리 중에도 홈(첫 화면으로 초기화)·파일 고르기·끌어다 놓기·파일 바꾸기 허용. 진행 중인 작업은 서버 대기열에서 계속되고
    헤더 알약·완료 알림으로 보임 (화면만 떠남). 처리 중 잠금은 **요약 방식·시작하기만** (지금 돌고 있는 문서에 대한 것)
  - 안내 문구: '처리 중에는 파일·요약 방식 선택과 시작하기를 쓸 수 없습니다' → '다른 파일을 올리거나 목록을 봐도 이 작업은 계속됩니다…'
  - 함께 고친 것: 처리 중에 다른 파일을 올리면 **예전 업로드의 추출 진행(쪽 8/10)이 새 파일 화면에 섞여 보이던** 문제 →
    업로드 진행 콜백이 자기 실행(request)일 때만 화면을 바꾸게
- 확인: frontend 46 + tsc. 브라우저(가짜 AI 호출마다 4초, 테스트 DB): 수정 전 코드로 #1 재현('텍스트 읽는 중… 쪽 2/10' 진행 화면) →
  수정 후 예전 결과가 보임. #2 진행 화면에서 파일 바꾸기 버튼 활성·홈 → 첫 화면·알약 유지, 처리 중 다른 파일(ko_report) 시작 → 작업 2건(대기열),
  두 번째 파일 화면은 자기 진행('텍스트 추출 중…')만, 둘 다 완료 후 결과. index-status·block-navigation PASS
- 화면 정의서 SCR-02 의 '처리 중 잠금' 과 달라짐 (대기열 도입에 따른 사용자 결정) — 산출물 반영 필요

## v0.27 — 2026-12-03 · sud-ws(작업 큐·WS) 와 main(유사 검색 색인·요약 스트리밍) 병합 (ARCHITECTURE D24)
- 배경: sud-ws `d33d787`(v0.25: WS 기능·작업 큐·목록 실시간) 와 main `cdbee8c` 이후 5커밋
  (v0.25 백엔드 방어 처리, v0.26 유사 검색 색인, 산출물 2건, `299b2f5` 요약 진행 단계·글자 스트리밍)을 sud-ws 위에서 합침
  (git merge 대신 작업 트리에만 반영, 커밋은 사용자). 두 브랜치가 모두 'v0.25' 를 써서 이번은 v0.27
- 충돌 6건 해결
  - `summarize.py`: 진행 알림을 main 형식(`step`/`page`/`pages`/`delta`)으로 하나 + sud-ws 의 구간 제목·컨텍스트 초과 시 잘라서 재시도·알림 실패 보호
    (sud-ws 의 시작 알림 `{"stage": "summarizing"}` 은 워커가 직접 기록하므로 뺌)
  - `routers/documents.py`: 업로드 = main `_stream_events` + sud-ws 작업 추적, IF-02 = main `?stream=1` + sud-ws 파이프라인 점유·색인 직렬
  - `App.tsx`: 요약은 sud-ws 작업 경로, 따라가는 작업의 progress 에서 단계·`draft` 를 꺼내 `Processing` 에 (jobNote 는 구간 제목만)
  - `Processing.tsx`: 대기 문구(sud-ws) + 단계 문구·생성 중 미리보기(main) 함께
  - `DocumentList.tsx`: 진행 작업 행·배지(sud-ws) + 색인 상태 배지·다시 색인(main) 함께, `client.ts`: 양쪽 타입·API
- 병합하며 고친 것
  - 작업 워커 `_progress_cb`: main 형식 기록 + final `delta` → `progress.draft` 누적 (다시 시도 시 비움)
  - 목록·알약 배지(`stageDetail`): 새 형식 '요약중 2/5구간'·'요약중 1/3묶음'·'최종 요약 작성중' (예전 형식도 읽음)
  - sud-ws 에 있던 타입 오류 6건: `followJob` 의 문서 번호 null 처리, `useJobs.test.ts` 생성자 매개변수 속성(erasableSyntaxOnly)
  - `/api/jobs` 응답이 예상과 다르면(작업 API 없는 백엔드·모킹) 화면 전체가 멈추던 것 → 빈 목록으로 (`useJobs.applySnapshot`)
  - e2e 모킹(`index-status`·`missing-file`)에 작업 API 추가, ARCHITECTURE 결정 번호 겹침(D23 ×2) → 작업 큐를 D24 로
- 확인: backend pytest 195 (+2 작업 progress·draft), frontend 46 + tsc. 브라우저(가짜 AI, 호출마다 1.5초 지연):
  업로드 → 작업 큐로 요약(`POST /api/jobs` 만) → '긴 문서를 나눠 메모하는 중… 조각 2/3' → '최종 요약 작성 중…' → 결과,
  구간별은 '구간 2/6 · 3. 구성요소 정의' 처럼 제목까지, 헤더 알약도 같은 단계. 콘솔 오류 없음. index-status·block-navigation PASS
- 기존 실패 (병합과 무관 — main 그대로도 같은 자리): smoke 5단계 'filechooser', missing-file 단언(36행). 테스트 백엔드를 8010 에 띄우면 WS(:8000 고정)가 실패해 폴링으로 동작
- 사용자 확인: 실제 모델로 작업 경로 요약 시 '최종 요약 작성 중' 아래 생성 중 미리보기가 나오는지, WS 가 붙는지(8000 실행)

## v0.26 — 2026-12-02 · 유사 검색 색인 실패를 막고 화면에 드러내기 (ARCHITECTURE D23)
- 문제 (분석: `report/2026-12-02-embedding-index-failure-analysis.md`): 800자 청크가 표·숫자 때문에 515~798토큰이 되어
  임베딩 서버(llama-server 기본 한도 512토큰)가 거절 → 한 청크만 넘쳐도 문서 전체가 색인에서 빠지고, 경고 로그만 남아 화면에선 알 수 없음.
  운영 DB 기준 요약된 37건 중 7건(19%)이 유사 검색에서 빠져 있었음
- 원인 제거 (설정): `ai.embedding.args: ["-ub", "2048", "-b", "2048"]` — 임베딩 서버가 한 번에 받는 토큰 수를 2048 로.
  bge-m3 는 8192토큰까지 받음. **실제 모델의 메모리·속도 확인은 사용자 측정**
- 안전망 (`services/search.py`): 묶음(16개)이 실패하면 하나씩 다시, '입력이 너무 길다' 면 그 청크를 줄바꿈·띄어쓰기 경계에서 반으로 나눠 다시(재귀).
  모델 없음·시간 초과는 나눠도 소용없으니 바로 실패. v0.25 응답 개수·차원 검증은 그대로(다시 보내지 않음)
- 드러내기
  - DB `documents.index_status`(pending|ok|failed)·`index_error`·`indexed_at` (schema.sql ALTER 자동 적용). 요약 후 색인 결과를 기록
  - IF-03 행 `index_status` = ok | failed | pending | missing(요약됐지만 현재 모델 청크 없음 — 예전 실패·모델 변경) | null(요약 전), `index_error`
  - IF-06 응답 `summarized_documents`·`failed_documents` → 화면 "요약된 문서 37건 중 30건만 유사 검색 대상입니다 (색인 실패 7건) …"
  - 목록: 문서명 옆 '유사 검색 제외'(빨강, 이유 툴팁) · '색인 없음'(노랑) · '색인 중' + **다시 색인** 버튼
  - `POST /api/search/reindex?document_id=` (문서 하나) / 생략 시 색인 없는 요약된 문서 모두 — **하나가 실패해도 다음 문서 계속**, 응답 `failed[{document_id, error}]`
  - 기준 문서 유사 검색에서 색인이 실패하면 `INDEX_FAILED` "유사 검색용 색인을 만들지 못했습니다: …" (예전엔 MSG-04 '요약에 실패했습니다')
- 확인: backend pytest 179 (+13 `test_index_status.py`), frontend 30 (+3) + tsc, 새 e2e `e2e/index-status.mjs`(API 모킹) PASS,
  block-navigation PASS. 임베딩 서버 실행 명령에 `--embeddings -ub 2048 -b 2048` 이 붙는 것 확인(모델은 띄우지 않음)
- 기존 실패 (이번 변경과 무관, v0.24 화면 변경 후 e2e 미갱신): smoke.mjs 5단계 'filechooser' 대기 초과, missing-file.mjs 단언 실패
- 사용자 할 일: 백엔드 재시작(설정·스키마 반영) → 임베딩 메모리 확인 → 목록에서 '다시 색인' 또는 `POST /api/search/reindex` 로 빠진 7건 복구

## v0.22 — 2026-12-02 · 요약 결과 방식별 보관·조회 + 결과별 삭제 (ARCHITECTURE D22)
- 요청 1: 기본/구간별 중 한 가지만 저장되고, 방식을 바꿔 다시 요약하면 이전 결과가 덮어써짐 → 둘 다 남기고 조회
  - DB: `summaries` 기본키 `(document_id, mode)`, `keywords` 에 `mode` + 기본키 `(document_id, mode, idx)` (schema.sql).
    이전 DB 는 시작할 때 자동 변환 — 기존 키워드에 그 문서 요약의 방식을 붙여 결과를 잃지 않음 (두 번 실행해도 안전)
  - API: IF-04·IF-05 `?mode=` (생략 = 가장 최근), IF-04 `modes`, IF-03 행 = 요약 결과(문서 × 방식, `mode`·`summarized_at`·`result_count`)
  - 화면: 목록에 '요약 방식' 열(기본/구간별/요약 전)·날짜는 결과를 만든 날, 행을 누르면 그 방식의 결과를 엶.
    결과 화면에서 이미 저장된 방식으로 바꾸면 다시 요약 없이 그 결과로 전환('저장된 결과: 기본(보는 중) · 구간별'), 다운로드도 보고 있는 방식
- 요청 2: 히스토리에서 결과별 삭제 + 파일·DB 정리
  - `DELETE /api/documents/{id}?mode=`: 그 결과만 삭제, 문서의 마지막 결과면 문서까지 (원문·키워드·임베딩 CASCADE + 업로드 원본·변환 PDF 파일).
    `mode` 생략 = 문서 전체(요약 전 문서). 업로드 폴더 밖 경로는 지우지 않음
  - 목록 행마다 '삭제' 버튼 → 확인 창 (마지막 결과면 '업로드한 파일(변환 PDF 포함)과 원문도 함께 지워짐, 되돌릴 수 없음'). 보고 있던 결과를 지우면 첫 화면으로
- 확인 (1차): backend pytest 160 (+12 `test_results.py`: 방식별 보관·조회·다운로드, 삭제·파일 정리·Office 변환본, 폴더 밖 파일 보호, 이전 DB 변환),
  frontend 27 (+3 삭제 확인 문구) + tsc, 화면 스모크 65/66 (+8: 저장된 방식 전환, 목록 두 행, 결과 삭제·마지막 삭제 404),
  missing-file·block-navigation PASS. 스모크 1건('넓은 표 + 스플리터 최대')은 v0.21 부터 있던 실패
- **피드백 수정 (같은 이름 업로드 구분)**: 사용자 보고 '삭제가 인덱스만 보는 것 같다' — 같은 파일을 두 번 올린 문서(문서 31·33)에서
  위 두 행은 '결과만 삭제', 맨 아래는 '마지막이라 원문 삭제' 경고. 운영 DB 를 읽기 전용으로 확인하니 위 두 행 = 문서 33 의 기본·구간별,
  아래 = 따로 올린 문서 31 (결과 1개) → 판단은 문서별로 맞았지만 화면에서 같은 업로드인지 구분할 방법이 없었음
  - 목록 정렬: 같은 업로드(문서)의 결과끼리 붙임 (문서의 가장 최근 활동 순 → 그 안에서 최근 결과 순), 둘째 행부터 '└ 같은 업로드'
  - 목록 열: '날짜' → **업로드**(MM-DD HH:mm) · **요약**(결과 만든 시각). IF-03 행에 `doc_modes` (그 업로드에 저장된 방식들)
  - 확인 창: `'파일명' (12-02 14:31 업로드) 의 구간별 요약 결과를 삭제할까요?` + "이 업로드에 '기본' 결과가 남으므로 파일·원문 유지"
    또는 "마지막 결과라 파일까지 삭제 · **같은 이름의 다른 업로드에는 영향이 없습니다**"
  - 확인: backend 161 (+1 같은 업로드 붙임 순서), frontend 27, 스모크 66/67 — 같은 파일을 한 번 더 올려 '묶음 표시·이 업로드에 남는 결과·
    한쪽 업로드 마지막 결과 삭제 후 다른 업로드 파일 200' 까지 확인. missing-file·block-navigation PASS
- 남은 것: ERD 산출물(pptx)·화면 정의서 SCR-05 에 반영 안 함. 운영 DB 는 이미 새 구조로 변환됨(읽기 전용 조회로 확인)

## v0.21 — 2026-12-02 · 프로그램 이름 Dr.Doc(똑똑) 반영
- 화면: 헤더 'PDF 요약 도구' → **Dr.Doc 똑똑** (똑똑은 작은 회색 글씨, 누르면 홈 그대로), 브라우저 탭 제목 'Dr.Doc 똑똑'
- 백엔드 표기: API 문서 제목(FastAPI title), 실행기 설명, pyproject 설명, config.yaml·schema.sql 머리 주석
- 문서: README 제목, PRD 개요, DEVLOG 머리말(이름·버전 규칙·v1.0.0 태그)
- 바꾸지 않음: 내부 식별자 `pdfbrief`(DB 이름·컨테이너·`PDFBRIEF_*` 환경변수·로거·frontend 패키지명) — 바꾸면 기존 DB·설정이 끊김.
  과제 산출물·요구사항 정의서 파일명('PDF Brief AI 시스템 …'), bench(모델 벤치 도구)
- e2e: 홈 버튼 찾기를 이름 'Dr.Doc 똑똑' 으로 (smoke.mjs, missing-file.mjs)

## v0.19 (예정) — 2026-12-01 · 요약 결과에서 '결론' 소제목 제거
- 요청: 요약 결과에 고정으로 붙는 '개요 / 핵심 내용 / 결론' 중 '결론' 소제목을 뺌. 소제목은 LLM 출력이 아니라 화면·내보내기의 고정 문구
  (LLM 은 overview·key_points·conclusion JSON 만 냄 — 프롬프트·API·DB 는 그대로)
- 결론 내용은 소제목 없이 한 칸 띄운 맺음 문단으로 남김 (비어 있으면 안 보임, 예전 '-' 표시 없앰)
  - 화면: 요약 탭(`SummaryView`), 키워드 탭 요약문 칸(`KeywordView`), `.conclusion` 위 여백
  - 다운로드: .txt 는 빈 줄 + 문단, .pdf 는 위 여백 10pt 문단 (`export.summary_lines` 스타일 `end`)
- 확인: backend pytest 148 (다운로드 테스트에 '결론' 없음·맺음 문단 위치 확인 추가), frontend 24 + tsc, 화면 스모크 57/57 (요약 화면 캡처 확인)

## v0.18 — 2026-12-01 · Office 변환 PDF 한글 깨짐 수정: 변환 전 글꼴 통일 (ARCHITECTURE D21)
- 사용자 보고: docx 요약은 정상인데 미리보기(변환 PDF) 한글이 빈칸
- 원인: 문서 글꼴(나눔스퀘어·맑은 고딕)이 없으면 LibreOffice 가 한글 없는 번들 글꼴(LinuxLibertine 등)로 찍음. 게다가 headless 변환은
  시스템 글꼴을 보지 못함 (macOS 실측: 'Apple SD Gothic Neo'·'Arial Unicode MS' 로 바꿔도 못 찾음). 글자 값은 남아 추출·요약은 정상
- 수정 (`services/office_fonts.py`): 변환 전에 문서의 모든 글꼴 이름을 config `office.fonts` 후보 중 이 PC 에 설치된 첫 번째로 바꾸고
  (기본: Malgun Gothic → Apple SD Gothic Neo → NanumGothic → Noto Sans CJK KR → Noto Sans KR, 기호 글꼴은 유지),
  그 글꼴 파일을 변환용 임시 프로필 `user/fonts` 에 링크. 후보가 하나도 없으면 바꾸지 않음
- 구형 doc/xls/ppt 는 먼저 docx/xlsx/pptx 로 바꾼 뒤 글꼴 통일 → PDF (LibreOffice 2회). 종류는 내용으로 판별(`office.sniff_suffix`,
  전에는 구형이면 모두 .doc 로 넘김)
- 실측 (이 PC, 사용자 docx 2개 + doc 1개): 한글 정상, Apple SD Gothic Neo 임베드, 변환 2초대. 글꼴이 바뀌어 쪽수가 달라질 수 있음 (7→8쪽)
- 확인: backend pytest 148 (+11 `test_office_fonts.py`)

## v0.17 — 2026-12-01 · sub-office-to-pdf 통합: Office(docx/xlsx/pptx) 업로드 (ARCHITECTURE D21)
- 가져옴 (sub-office-to-pdf `242ba24`, v0.15 기준 브랜치 → v0.16 위에 합침. git merge 대신 작업 트리에만 반영, 커밋은 사용자)
  - 백엔드: `services/office.py` (LibreOffice headless 로 PDF 변환), `libre_office_install.py` (시작 시 없으면 OS 별 자동 설치, `PDFBRIEF_SKIP_OFFICE_INSTALL=1` 로 끔),
    업로드 검증(ZIP 핵심 부품 / OLE 서명), `file_type='office'` (schema.sql 제약 자동 갱신), `/file` 변환 PDF, `/api/config.office`, config `office.{bin,timeout_s}`·허용 확장자
  - 표 탐색 격리: `find_tables()` 세그폴트(LibreOffice 변환본) 대비 자식 프로세스(`_tables_child.py`)에서 실행
  - 화면: Office 파일 선택·변환기 없음 안내·변환 대기 미리보기·'Office 문서 변환 중…'·모델 패널 'Office 변환'·문서 정보 'Office 변환'·MSG-01 문구
  - 테스트: `test_office.py`(가짜 soffice 로 검증·변환·업로드), `test_office_install.py`, 표 격리 2개, `Processing.test.tsx`
- 충돌 해결: `Processing.tsx` (v0.16 의 '그림 속 글자 항상 읽기'·구간별 안내 + Office 안내), `format.ts` (Office 변환 표시 + openai 이전 저장분 주석)
- 스모크: MSG-01 예시를 `.docx` → `.txt` (docx 가 이제 허용), 'Office 변환기 없음 안내' 확인 추가
- 확인: backend pytest 137 (+18), frontend 22 + tsc, 화면 스모크 57/57. 이 PC 에 LibreOffice 가 없어 실제 변환은 미확인 (사용자)

## v0.16 — 2026-12-01 · UI 개선: 구간별 요약 번호 넘김 · 로컬 모델만 · 그림 속 글자 항상 읽기 · 넓은 화면 (ARCHITECTURE D20)
- 구간별 요약: 통째 나열 → 1·2·3… 번호와 ‹ › 로 한 구간씩 카드 (`SectionPager`, '3 / 6 구간', 번호 툴팁에 제목·쪽 범위)
- ChatGPT 제거 (화면·로직): 요약 모델 선택지·MSG-07 안내·모델 패널 항목, `OPENAI_API_KEY`(.env.example), config `ai.llm.openai`, `config.openai_key`,
  LocalAI 키 확인. IF-02 `llm` 은 `local`/`ollama` 만 (`openai` 422). DB 제약은 이전 저장분 호환으로 유지
- 그림 속 글자 읽기: 체크박스 제거, 기본 켬 (`extract.image_ocr.enabled: true`, 코드 기본값도). API 는 `image_ocr=false` 로 끌 수 있음
- 넓은 화면: 최대 폭 1320px 제거 + 좌우 여백 `clamp(12px, 1.5vw, 28px)`, 미리보기 기본 폭 = 작업 영역의 30% (최소 380px, 더블클릭하면 다시 자동)
- 결과 후 요약 방식 변경 → 요약하기 다시 활성: 같은 방식이면 비활성(이유 툴팁), 방식을 바꾸면 같은 문서를 업로드 없이 그 방식으로 다시 요약(IF-02 만).
  목록에서 연 저장 결과는 요약 방식 라디오를 그 결과의 방식으로 맞춤
- 확인: backend pytest 119, frontend 19 + tsc, 화면 스모크 56/56 (모델 선택·체크박스 없음, 구간 번호 이동, 2560px 여백·미리보기 폭, 방식 바꿔 다시 요약)

## v0.15 — 2026-12-01 · 요약 방식 선택 (기본 / 구간별)
- 요청: 문서가 길든 짧든 요약이 하나로만 나옴 → 내용 구간을 나눌 수 있으면 구간별로 요약. 요약 시작 전 옵션으로 선택 (ARCHITECTURE D19)
- 백엔드
  - IF-02 요청 `mode: "default" | "sections"` (생략 = default, 기존과 동일). 응답·상세 `summary.mode`, `summary.sections[{title, page_from, page_to, summary, key_points[]}]`
  - 구간 나누기 `summarize.split_sections` (규칙 기반): `[제목]` 블록 → 없으면 '제N장·Ⅰ.' 번호 제목 → 없으면 쪽 단위. 작은 구간은 합치고 최대 8개, 짧은 문서(3,000자 미만)는 나누지 않음
  - 구간마다 JSON 요약(구간이 6,000자를 넘으면 조각 메모 후) → 구간 요약을 합쳐 기존 최종 프롬프트로 전체 요약·키워드 (기존 map-reduce 의 조각 메모 자리)
  - DB `summaries.mode`·`summaries.sections JSONB` (schema.sql ALTER 자동 적용), .txt/.pdf 다운로드에 '구간별 요약'
  - 설정 `summary.sections.{min_chars: 1500, max_sections: 8, key_points: "2~4"}`. 가짜 AI 도 구간 요약 형식으로 답함
- 화면: 업로드 카드 '요약 방식 ○기본 ○구간별', 처리 중 '구간별로 요약 중…' + 안내, 요약 결과 '구간별 요약 N개 구간' (제목·쪽 범위·요약·요점, 키워드 굵게).
  나눌 수 없으면 '전체 요약만 만들었습니다' 안내. 구간별은 제한 시간을 늘림 (ai_timeout × 10)
- 확인: backend pytest 118 (+구간 나누기 4, API 2), frontend 19 + tsc, 화면 스모크 47/47 (arch_10p 구간별 → 6개 구간). 실제 모델로 구간 품질·시간 확인은 사용자

## v0.14 (예정) — 2026-12-01 · ojh-sub 통합 (블록·Surya 1회 판독·진행 스트리밍·실문서 벤치) + HTTPS 설정
- 팀 회의 결정: dev_lsh 를 바탕으로 ojh-sub(오지훈) 기능을 합침. 그림 읽기 = Surya, 3회 읽기는 버리고 1회 (속도), PyMuPDF 구조 분석 유지 (ARCHITECTURE D17)
- 가져옴 (ojh-sub `dee47b1`)
  - 실문서 벤치: `bench/samples_real` 9종 + 기대값, `model_bench/layout_bench.py`, `backend/tests/test_layout_bench.py`
    (실제 모델 — `PDFBRIEF_LAYOUT_BENCH=1` 일 때만 실행, 평소 pytest 는 건너뜀). census 기대값에 그래프 값 `chart_values` 6개 추가
  - 진행 스트리밍: IF-01 `?stream=1` → NDJSON `{"page","pages","step"}` … `{"done", result|error}`. 화면에 '쪽 3/10 · 글자 인식 중', '그림 2/5' + 진행 막대
  - 블록: `pages.blocks` JSONB (schema.sql ALTER 자동 적용), IF-04 응답, 원문 패널 블록 종류 뱃지·마크다운 표·'그림 판독' 표시, 미리보기 블록 겹쳐 보기('블록 표시')
  - 텍스트 경로 구조: 제목(글자 크기·번호)·본문·표·읽기 순서 — `routing.blocks_from_lines` 로 나눠 우리 띄어쓰기 복원 줄을 넣음
  - Surya 파서 `services/surya.py`, ModelSpec `system`, 요약 프롬프트의 [종류] 표시 규칙, `find_pages` 표시 제외, `lib/{progress,blocks,markdown}.ts` (+테스트)
- 바꿈
  - 그림 읽기 모델 Gemma 4 비전 → **Surya 2.5 Q8_0** (`ai.figure`, `--special`, 환각 억제 시스템 프롬프트), 조각마다 1회. 조각은 300dpi + 여백 2%
  - 추출 결과를 블록 중심으로: 빈 그림 블록 자리에 Surya 블록(표는 마크다운)을 끼워 넣고, 쪽 텍스트는 '[종류] 내용' 으로 다시 만듦. 쪽에 이미 있는 글과 같은 조각은 제외
  - 선으로 그린 표 → 마크다운 표 (find_tables 칸 + 띄어쓰기 복원 줄, 병합 칸으로 어긋난 열 합치기, 글자 20% 이상 잃으면 표로 안 바꿈 — arch_10p 표 확인)
  - OCR 의 HTML 표 → 마크다운 표. 요약 결과·검색 색인에서 [종류] 표시 제거. 모델 상태·`models_cli` 에 그림 읽기 모델
- **HTTPS (요청)**: 기본 끔, `HTTPS_ENABLED=1` + `SSL_CERTFILE`·`SSL_KEYFILE` (config.yaml `server.https/certfile/keyfile` 보다 우선)
  - 실행기 `uv run python -m app` (config 의 주소·포트, `--port`). 파일이 없으면 로그 + exit 1, `uvicorn` 직접 실행 + HTTPS 면 시작 거부
  - 프론트: vite 프록시 `API_URL=https://…` + `NODE_EXTRA_CA_CERTS`(권장) / `API_INSECURE=1`. `.gitignore` 에 `*.pem *.key *.crt certs/`, `.env.example` 주석
  - README '2. 실행 > HTTPS': mkcert 발급 절차, 브라우저 경고 이유
- 확인: backend pytest 111 (+layout bench 9 건너뜀), bench 23, frontend 19 + tsc, 화면 스모크 52 — **HTTPS 백엔드(자체서명)·http 백엔드 둘 다** 통과.
  인증서 없음·uvicorn 직접 실행 시 시작 거부, 프록시 3방식(CA 없음 502 / NODE_EXTRA_CA_CERTS / API_INSECURE) 확인. 실제 모델(Surya) 확인은 사용자
- **사용자 실측** (실문서 벤치 9종 전체, 2분 5초): 7종 통과, 95/98 항목. census 54.5s(ojh-sub 74~247s)·그래프 값 6/6, arch_10p 2.4s(71.6s) → BASELINE.md
  - census `blocks:image>=8` 실패 → 그림 블록을 Surya 결과로 바꿔 끼운 구조 탓. **그림 블록은 남겨 안의 글을 담고, Surya 표는 바로 뒤 표 블록으로** 수정 (ojh-sub 와 같은 모양, 재측정 필요)
  - bar_chart `tables>=2` 실패 (1개) → 수치 10개는 모두 읽음. 3개 차트 중 2개는 표가 아닌 글로 나옴 — **사용자 결정: 표 기대값 2→1** (`expected/bar_chart.json` note)
  - backend pytest 112
  - **재측정: census 21/21 (55.0s), bar_chart 16/16 (14.3s) → 실문서 벤치 9종 전체 통과**

## v0.13 — 2026-11-30 · 표·그래프 놓침 보완 + 분석형 요약
- 사용자 테스트 (인포그래픽 캡처 1장, '결혼 계획·의향'): 왼쪽 글자와 사진만 나오고 가운데·오른쪽 막대그래프가 원문에서 빠짐,
  사진 블록에 대한 그림 읽기 모델의 "그래프가 보이지 않습니다…" 답이 원문에 그대로 들어감
  - 로그: 그 이미지에서 채울 블록 1개 (`figure fill jobs=1`) → Unlimited-OCR-2 가 그래프를 **내용 빈 image 블록으로 표시하지 않음**
    (다른 종류로 표시했거나 아예 건너뜀 — 원본 출력은 저장하지 않아 미확인, 이제 블록 요약을 로그에 남김)
- 보완 (`extract.py`)
  - 내용이 빈 블록은 종류와 무관하게 그림 읽기 (image 외 chart·table 등), `<FORK>` 가 빠진 블록도 빈 블록으로 처리
  - **블록 밖 잉크 검사**: 쪽 이미지에서 배경색과 다른 픽셀 중 OCR 블록 어디에도 안 들어간 비율이 25% 이상이면(모델이 그래프를 건너뜀)
    쪽 전체를 그림 읽기로 한 번 더 (`extract.figure_fill.uncovered_ink_ratio`). 위 캡처 기준 그래프가 빠지면 74%
  - 그림 읽기 프롬프트: 막대그래프는 '항목: 범례 값, 범례 값' 한 줄씩, 글자 없는 사진은 '없음' → 원문에서 제외 ("보이지 않습니다" 류 문장도 제외)
  - 로그: OCR 마다 `ocr blocks=… 빈블록=… 그림읽기=… 블록밖잉크=…%`
- 요약 프롬프트를 '간단 요약' → **'꼼꼼한 분석'** 으로: 목적·대상 파악, 수치 원문 인용, [그림] 의 그래프·표도 비교·최고/최저·증감까지,
  개요 3~4문장 · 핵심 내용 4~6개(설명 2~3문장, 수치 근거 필수) · 결론 2~3문장, 근거 없는 추측 금지.
  긴 문서 조각 메모도 5줄 → 10줄 + 그래프 비교. LLM `max_tokens` 2048 → 3072
- backend pytest 92 (+3: 빈 블록 종류 무관·블록 밖 잉크·'글자 없음' 답 제외)

## v0.12 — 2026-11-30 · PDF 구조 분석으로 OCR 대상 선정 + 띄어쓰기 복원
- `services/pdf_layout.py`: 쪽마다 PDF 내부 정보만으로 판단(모델 없음, 77쪽 4.0초)
  - 글자 충분 → 텍스트 레이어 + 큰 그림(그래프·캡처)만 영역 OCR (로고·반복 배너·글자 덮인 이미지 제외), 본문 뒤 '[그림 n]'
  - 글자 없음 + 이미지·도형 → 쪽 전체 OCR / 아무것도 없음 → 빈 쪽 건너뜀 / 깨진 텍스트 레이어 → 쪽 전체 OCR
- 띄어쓰기 복원: rhwp PDF 는 공백 문자 없이 글자를 찍어 추출 텍스트에서 띄어쓰기가 사라짐 → 글자 간격 > 글자 크기 1/4 이면 공백
- 숫자 누락 의심은 오판: 서비스 추출은 정상, 대화에 첨부한 재저장 PDF(Pdftools SDK)의 추출 문제였음
- 실제 77쪽 보도자료: 쪽 전체 OCR 4→2회, 빈 쪽 2쪽 건너뜀, 그래프 영역 OCR 89회(43쪽) 추가 — 처리 시간 증가 예상(실측 필요)
- (결정) 그림 영역 OCR 은 **기본 끔** + 업로드 카드 '그림 속 글자도 읽기 (느림)' 체크박스로 문서마다 켬
  (IF-01 폼 `image_ocr`, `/api/config.image_ocr_default`, 처리 중 안내 문구)
- config `extract.image_ocr`(enabled: false), `broken_text_ratio` / backend pytest 84, 화면 스모크 45
- **인포그래픽 쪽이 소제목만 나오던 문제 (인구주택총조사 7·8쪽) 해결 — 그림 채우기**
  - 원인 (실제 모델로 확인): Unlimited-OCR-2 는 그래프·도표를 `image` 블록으로 표시만 하고 **내용을 비워 둔다**.
    7쪽 150dpi: 블록 13개(제목 6 + 내용 빈 image 7) → 39자. 300dpi 로 올려도 빈 image 32개. 그래프 영역만 잘라 줘도 빈 image 1개
    → 그림 영역 OCR(89회)이 효과 없이 시간만 3배였던 이유도 같음
  - 해결: OCR 출력의 블록을 해석해 **내용이 빈 큰 image 블록(쪽의 3% 이상, 쪽당 8개)** 을 좌표대로 잘라 `ai.figure`(Gemma 4 E2B 비전)로 읽고 그 자리에 `[그림]` + 결과.
    '그림 속 글자도 읽기' 의 그래프 영역도 Unlimited 대신 그림 읽기 모델로. 모든 쪽 OCR 후 그림을 한꺼번에 처리(모델 전환 1번), 그림 하나 실패해도 추출은 계속
  - 정리: 제목 블록의 `<LEVEL1>` 표시가 본문에 새던 문제(backend `clean_ocr_text`, bench `normalize_ocr`), Gemma 마크다운(`**`, 글머리표, `\*`, 표 구분줄) 제거
  - 실측 (M1 Pro, 77쪽 문서 1~10쪽, 그림 읽기 켬 기본값): 7쪽 39자 → **867자**, 8쪽 → **1,127자** (표·범례·연도별 값까지), 그림 12개 모두 채움.
    10쪽 61초 = 쪽 OCR 2회 22초 + 그림 읽기 12회 36초 (그림당 1.0~6.3초). 이 문서에서 쪽 전체 OCR 은 7·8쪽뿐이라 77쪽 전체도 약 +36초
  - config `ai.figure`, `extract.figure_fill`, 모델 패널 '그림 읽기' 줄, `ocr_model` 에 쓴 모델을 ' + ' 로 함께 기록 / backend pytest 89, bench 16, 화면 스모크 48

## v0.11 (예정) — 2026-11-30 · 사용 중인 모델 목록 패널
- 화면 오른쪽 가장자리 '‹ 모델' 탭 → 패널. 열리면 같은 탭이 패널 왼쪽 가장자리에 붙어 '› 닫기' 로 바뀜 (Esc 도 닫기, 열림 상태 브라우저에 저장),
  화면 위에 겹쳐 떠 배치가 밀리지 않음
- 표시: OCR 후보(사용 중 / 예비 / 준비 안 됨 + 이유), 요약 LLM(로컬·ChatGPT), 임베딩, HWP 변환기, 가짜 AI 모드 안내, 새로고침
- 데이터는 `/api/config` 의 모델 상태 (백엔드 config.yaml 기준, 모델은 실행하지 않음)
- 화면 스모크 39항목 (+3), 실제 설정으로 표시 확인 (Unlimited-OCR-2 사용 중 · Gemma 4 비전 예비 · Gemma 4 · bge-m3 · rhwp, ChatGPT 키 없음)

## v0.10 (예정) — 2026-11-30 · 긴 문서 처리·키워드 화면 반응형·확대 팝업 겹침 수정
- 긴 문서 (DF-02 해결): 쪽수 상한 50 → 300, **넘으면 일부만 처리하지 않고 업로드 거절** ("N쪽, 300쪽 이하만") — PDF 는 고르는 즉시 화면에서 안내
  - 77쪽 문서가 전부 추출·요약 (이전: 50쪽에서 잘림), `/api/config.max_pages`
  - 미리보기 썸네일 30장 상한 제거 → 모든 쪽, 화면에 보일 때만 렌더(lazy), 큰 화면 쪽 이동 시 목록 따라 스크롤
- 키워드 화면에서 확대 팝업을 열면 원문·요약문 글자가 팝업 위로 겹치던 문제: 팝업을 body 포털로 (sticky 미리보기 칸의 쌓임 맥락 탈출)
- 키워드 화면 반응형 (결과 영역 폭 기준 container query): 범례 줄바꿈·칩 아래로, 칩 두 줄 + '모두 보기/접기', 760px 미만이면 원문·요약문 1열
- 테스트: backend 73 (+2), 화면 스모크 43 (팝업 겹침·좁은 폭·긴 문서 77쪽 LONG_PDF)

## v0.09 (예정) — 2026-11-30 · HWP/HWPX 업로드 저장·화면 연결
- DB: `documents.file_type` 에 'hwp' 허용 + 기존 DB 는 시작 시 제약 자동 교체 (schema.sql DO 블록, 이미 바뀌었으면 무동작)
- 추출 결과에 변환 PDF 포함(`Extracted.converted_pdf`, 변환 1회) → 원본 `<uuid>.hwp` 옆에 `<uuid>.pdf` 사이드카 저장
- `/api/documents/{id}/file`: HWP 는 변환 PDF 를 `<원본이름>.pdf` 로 반환, 사이드카가 없으면 다시 변환해 저장
- `/api/config` 에 HWP 변환기(rhwp) 준비 여부
- 화면: 허용 형식·MSG-01 에 HWP, 변환기 없으면 선택 즉시 안내, 업로드 전 'HWP 미리보기 안내' → 변환 후 PDF 미리보기,
  처리 단계 '한글(HWP) 문서 변환 중…', 문서 정보 'HWP 변환', 목록에서 연 HWP 도 변환본 미리보기
- `## HWP-SAVE`·`## HWP-MSG` 인계 표시 해소, xfail 테스트 해제 → backend pytest 71, frontend vitest 11
- 화면 스모크: 가짜 AI 모드가 아닌 백엔드에는 실행 거부하는 안전장치, HWP 흐름 4항목(HWP_SAMPLE 지정 시)
- 실제 모델 확인 스크립트 `frontend/e2e/real_flow.mjs` (단계별 시간·요약·키워드 출력)
- **실제 HWP 끝까지 확인** (rhwp v0.9.1, 실제 공문 정오표 .hwp, 실제 Gemma 4·bge-m3): 변환 0.5s → 요약 13s, 총 14.1s, 색인 성공.
  화면 스모크(가짜 AI + 실제 rhwp·HWP) 36/36
- 상세: `report/2026-11-30-hwp-save-ui.md`

## v0.08 — 2026-11-30 · HWP/HWPX 검증·변환 배관 (오지훈, 커밋 7393802)
- 업로드 검증: .hwp(OLE 서명) / .hwpx(ZIP + Contents/content.hpf), kind 'hwp'
- `app/services/hwp.py`: rhwp 네이티브 바이너리로 PDF 변환 (탐색: 설정 hwp.bin → RHWP_BIN → backend/bin/rhwp → PATH), 실패·시간 초과 MSG-03
- `tools/hwp_cli.py`(fetch·check·convert)·`hwp_os.py`, config `hwp` 섹션, 테스트 26건. 저장 연결은 `## HWP-SAVE` 로 인계

## v0.07 (예정) — 2026-11-30 · 미리보기 크기 조절 + 확대 팝업
- 미리보기와 결과 사이에 좌우 크기 조절 막대(Splitter): 드래그·키보드 ←/→·더블클릭 기본 폭, 폭은 브라우저에 저장, 결과 영역 최소 420px 보장
- 미리보기 큰 화면을 칸 폭에 맞춰 키우고 세로는 칸 안에서 스크롤 (이전엔 높이에 맞춰 줄여서 칸을 넓혀도 커지지 않음), 렌더 해상도 900→1400px
- 미리보기 오른쪽 위 +돋보기 → 확대 팝업: 2000px 렌더, 50~300% 확대, 페이지 이동, Esc·바깥 클릭·✕ 닫기, 이미지 파일도 지원
- 헤더 제목 'PDF 요약 도구' 클릭 → 홈(요약하기 첫 화면). 처리 중이면 진행 상태를 잃지 않게 탭만 이동
- 화면 스모크 테스트 23 → 32항목
- 상세: `report/2026-11-30-preview-resize-zoom.md`

## v0.06 (예정) — 2026-11-30 · DB 전환: SQLite → PostgreSQL 16 + pgvector
- 물리 ERD(deliverables 260) 컬럼 정의 그대로 `backend/schema.sql` 작성 (CHECK·FK CASCADE·trgm GIN·HNSW), 시작 시 자동 적용
- `app/db.py` psycopg 3 + 연결 풀로 재작성 (함수 형태 유지), DB 끊김 → 503 MSG-05
- 유사 검색을 pgvector `<=>` + HNSW 로 (numpy 전체 로드 제거), 목록 검색 ILIKE 이스케이프 (DF-04 / MIG-05), 목록 N+1 조회 제거
- 테스트 DB 분리 (MIG-09, 이름 `_test` 강제), Postgres 전용 테스트 9건 추가 → pytest 41건
- SQLite 데이터 이전 스크립트 `python -m app.migrate_sqlite` (ID 유지, 재실행 안전) — 실제 데이터 복사본으로 확인
- README: Docker DB 생성·.env·이전·테스트 DB·백업·문제 해결
- 상세: `report/2026-11-30-postgres-pgvector.md`
- (이어서) 운영 DB `pdfbrief-db` 생성 — 이 Mac 은 5432 를 로컬 PostgreSQL 17 이 사용해 5434 로 개방, `.env` 작성, SQLite 데이터 이전,
  pytest 41 통과. README 에 포트 충돌 안내 추가

## v0.04 (예정) — 2026-11-28 · 완성 프로그램 1차 (프론트·백엔드·3모델 연결)
- 근거 문서 반영: 요구사항 정의서(FR/NFR/IF), 화면 정의서(SCR/MSG) → DEV_PLAN Phase 2~4 재구성, PRD·ARCHITECTURE 갱신
- `backend/` (FastAPI): IF-01~06 + 설정/원본/재색인 API, SQLite(문서·페이지·요약·키워드·청크), 파일 서명 검증, 텍스트 레이어 우선 + OCR,
  분할 요약(map→reduce) + JSON 스키마 강제, 키워드 페이지 계산, 임베딩 유사 검색, .txt/.pdf(한글 폰트) 다운로드, 파일 로그, 가짜 AI 모드
- 3모델 연결: bench 의 `model_bench` 를 path 의존성으로 재사용 (llama-server 자동 기동, 설정 주입 `llamacpp.configure`, `Client(timeout=)`)
- `frontend/` (React+TS+Vite): SCR-01~05, Axios 공통 인스턴스에서 오류→MSG 변환, pdf.js 미리보기·스캔 판별, 키워드 하이라이트/필터/위치 이동
- 테스트: backend pytest 32, frontend vitest 10, 화면 스모크(헤드리스 Chrome) 23 — 모두 가짜 AI. 실제 모델 확인은 사용자
- README.md (설치·실행, NFR-09), `app.models_cli` (모델 상태·다운로드)
- 상세: `report/2026-11-28-app-v1.md`

## v0.03 (예정) — 2026-11-27 · Unlimited-OCR-2 실행
- 빌드 스크립트 수정: cmake 등 도구 확인, 패치 버전 고정(rev e9f7f4388b) + sha256 검증, 재실행 시 vendor 트리 초기화
  - 원인: 패치 저장소가 11-01 Vulkan 최적화로 패치를 갱신해 모델카드 해시와 불일치 → 원본으로 고정
- Unlimited-OCR-2 Q6_K 측정(M1 Pro): 샘플 3종 CER 0%, 9~18 s/page, GPU ~3.9GB
- 3GB용 설정 `unlimited-ocr-2:Q4_K (3GB)` 추가 (Q4_K, ctx 4096, 비전 모듈 CPU) → GPU ~2.1GB
- OCR 정규화: Unlimited-OCR-2 `<BLOCK>종류[좌표]<FORK>`, DeepSeek-OCR `<|ref|>종류<|/ref|>` 블록 이름 제거 (기존 결과 CER 재계산)
- `--no-mmproj-offload` 시 비전 모듈을 GPU 가 아닌 RAM 메모리로 집계
- llama-server 로그 파일명에 포트 추가 (CLI·플레이그라운드 동시 실행 시 덮어쓰기 방지)
- 상세: `report/2026-11-27-unlimited-ocr-2.md`
- (피드백 반영) 플레이그라운드 OCR 프롬프트 입력: 기본값 / 영문·한국어 '글자만 그대로' 프리셋 / 직접 입력, 사용 프롬프트를 결과에 기록하고
  대시보드에서 `모델 · 프롬프트 이름` 으로 구분. CLI `bench ocr -p "<프롬프트>"`
- 규칙 추가(CLAUDE.md): Claude 는 모델을 직접 실행해 측정하지 않음 — 측정은 사용자가 함

## v0.01 (예정) — 2026-11-27 · 모델 선정용 단위 테스트 하네스
- `bench/` 추가: OCR·임베딩·요약 LLM 후보를 교체하며 입출력·성능(정확도/시간/자원)을 측정하는 pytest + CLI + Streamlit 대시보드
- Ollama + OpenAI 호환(llama-server) 백엔드 지원 — Unlimited-OCR-2 가 Ollama 미지원이라 필요
- 정답을 아는 한국어 테스트 문서(디지털 PDF/이미지/스캔본) 생성기, 한국어 검색 테스트셋
- 1차 측정(M1 Pro): Gemma 4 E2B OCR CER 0~2%, bge-m3 Recall@1 1.0, Gemma thinking 끄면 요약 지연 약 1/3
- docs: PRD 신규 작성, DEV_PLAN phase 구성, ARCHITECTURE 기술 스펙·결정(D1~D5)
- 상세: `report/2026-11-27-model-bench.md`
- (피드백 반영) **llama.cpp 를 기본 엔진으로 전환**: llama-server 자동 기동/종료, HF GGUF 다운로드, `--reasoning` 으로 thinking 제어, `-lv 4` 메모리 분석 파싱
- (피드백 반영) 플레이그라운드: ConnectError 수정(준비된 모델만 기본 선택·실행, 원인/해결 안내), 모든 지표 ⓘ 툴팁·지표 설명 탭, 📦 모델 설치 탭
- (피드백 반영) 팀원용 `BENCH_GUIDE.md` (Mac/Windows 설치, 플레이그라운드, 모델 추가, 결과 공유, 문제 해결)
- 상세: `report/2026-11-27-llamacpp-default.md`
