// 하단 푸터: 모든 페이지 공통 (AppLayout에서 Outlet 아래에 배치)
export function Footer() {
  return (
    <footer className="footer">
      <span>Dr.Doc <span className="brand-ko">똑똑</span></span>
      <span className="footer-note">문서 요약 · OCR · 유사 문서 검색</span>
    </footer>
  )
}
