# 프론트엔드

Node 22.13 이상을 사용한다. 설치는 `npm ci`, 개발 서버는 `npm run dev`.

## 화면과 주소

- `/`: 새 문서 요약
- `/documents`: 저장 문서 목록
- `/documents/:documentId?mode=default`: 기본 요약
- `/documents/:documentId?mode=sections`: 구간별 요약

방식을 생략하면 백엔드에서 선택한 저장 결과를 열고 해당 방식으로 URL을 정규화한다.
`src/pages`는 화면, `src/layouts`는 공통 레이아웃을 담당한다. App은 중첩 라우트만 선언한다. AppLayout은 공통 헤더와 Outlet을 렌더링하고, AppProvider와 useAppController가 이동 중 작업 구독과 공유 상태를 유지한다.

Vite 개발·미리보기 서버는 상세 URL 직접 접속을 지원한다. 별도 정적 서버로 배포할 때는 `/api`와 정적 파일을 제외한 화면 경로를 `index.html`로 연결하는 SPA fallback 설정이 필요하다.

검증: `npm run build`, `npm run lint`, `npm test`. API를 대체하는 브라우저 회귀 검사는 개발 서버 실행 후 `node e2e/missing-file.mjs`로 수행한다.

문서 검색·목록·삭제·재색인·자동 갱신은 `useDocuments`가 담당한다. `DocumentsProvider`는 헤더 검색창과 목록 페이지에 같은 상태를 제공하며 화면 이동 시에도 유지된다. 검색 조건은 URL에 저장하지 않는다.

`/`는 UploadPage, 저장 문서 주소는 DocumentPage가 담당한다. 공통 원문·진행·결과 UI는 DocumentWorkspace에 두며, 저장 문서 조회는 useDocument가 수행한다. 업로드·이어보기와 연결되는 작업 상태는 기존 AppProvider에서 유지한다.

파일 선택·형식/크기/변환기 검증·업로드 진행·변환 미리보기는 `useUpload`가 담당한다. AppProvider의 컨트롤러에서 한 번 호출해 페이지 이동에도 전송 수명을 유지한다. 요약 작업 등록과 완료 대기는 컨트롤러에 남긴다. 업로드 회귀 검사는 `node e2e/upload-flow.mjs`로 수행한다(API 대체, 실제 DB·모델 미사용).
