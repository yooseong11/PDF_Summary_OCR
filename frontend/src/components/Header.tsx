// 상단 헤더: 프로그램 이름(Dr.Doc · 한국어 똑똑) + 메뉴 탭 (SCR-01 구성 요소 1·2). 제목을 누르면 홈(요약하기 첫 화면)으로.
// center: 시작 후 헤더 빈 공간에 들어가는 알약 바
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
export type Tab = 'upload' | 'list'

interface Props { tab: Tab; onHome: () => void; homeTitle: string; fakeMode: boolean; center?: ReactNode; jobPill?: ReactNode }

export function Header({ tab, onHome, homeTitle, fakeMode, center, jobPill }: Props) {
  return (
    <header className="header">
      <h1>
        <button type="button" className="home-link" onClick={onHome} title={homeTitle}>Dr.Doc <span className="brand-ko">똑똑</span></button>
        {fakeMode && (
          <span className="badge warn" title="백엔드가 가짜 AI 모드로 실행 중입니다. 실제 모델 결과가 아닙니다.">가짜 AI 모드</span>
        )}
      </h1>
      {center && <div className="header-center">{center}</div>}
      <nav className="tabs" aria-label="주 메뉴">
        {jobPill}
        <Link to="/" className={tab === 'upload' ? 'active' : ''} aria-current={tab === 'upload' ? 'page' : undefined}>요약하기</Link>
        <Link to="/documents" className={tab === 'list' ? 'active' : ''} aria-current={tab === 'list' ? 'page' : undefined}>문서 목록</Link>
      </nav>
    </header>
  )
}
