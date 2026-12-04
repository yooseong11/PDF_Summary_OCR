import { Link } from 'react-router-dom'

export function NotFoundPage() {
  return <main className="card"><h2>페이지를 찾을 수 없습니다</h2><Link to="/">요약하기로 돌아가기</Link></main>
}
