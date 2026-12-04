# 0001. 저장 문서 URL과 공통 레이아웃

## 결정
React Router BrowserRouter로 /, /documents, /documents/:id와 mode 쿼리를 지원하고, App은 중첩 Route만 선언하고 AppLayout이 공통 헤더·Outlet을 렌더링하며 UploadPage·DocumentPage를 나누고 앱 Provider는 작업 상태, 목록 Provider는 검색 상태를 유지한다.

## 이유
저장 문서를 직접 열고 새로고침·브라우저 이동으로 복원하면서 기존 작업 구독과 화면 디자인을 유지한다.

## 버린 대안
- 탭 state만 유지: 저장 문서 주소 공유와 브라우저 이동을 지원하지 못한다.
