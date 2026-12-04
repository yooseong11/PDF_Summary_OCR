// 문서 목록 검색 아일랜드: 헤더 중앙에 들어가는 검색어 | 검색 버튼 (문서명·키워드 검색)
interface Props {
  q: string
  loading: boolean
  onQ: (q: string) => void
  onSubmit: () => void
}

export function SearchIsland({ q, loading, onQ, onSubmit }: Props) {
  return (
    <form className="search-island" onSubmit={(e) => { e.preventDefault(); onSubmit() }}>
      <input
        className="search-input"
        value={q}
        onChange={(e) => onQ(e.target.value)}
        placeholder="문서명 또는 키워드 입력 (비우면 전체)"
        aria-label="문서 검색어"
      />
      <button className="btn primary island-btn" disabled={loading}>검색</button>
    </form>
  )
}
