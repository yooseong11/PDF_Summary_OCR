// SCR-03 요약 결과: 한눈에 보기 · 주요 내용 · 기존 저장 결론(있을 때) · 다운로드
import { useState } from 'react'
import { api, toApiError } from '../api/client'
import type { DocumentDetail } from '../api/types'
import { docInfoLine } from '../lib/format'
import { Highlighted } from './Highlighted'

export function SummaryView({ doc, onNew }: { doc: DocumentDetail; onNew: () => void }) {
  const [busy, setBusy] = useState<'txt' | 'pdf' | null>(null)
  const [error, setError] = useState<string | null>(null)
  const s = doc.summary!
  const download = async (fmt: 'txt' | 'pdf') => {
    setBusy(fmt); setError(null)
    try {
      await api.download(doc.document_id, fmt, doc.file_name)
    } catch (e) {
      setError(toApiError(e).message)
    } finally {
      setBusy(null)
    }
  }
  return (
    <div className="summary">
      <div className="doc-info">{docInfoLine(doc)}</div>
      <h3>한눈에 보기</h3>
      <p>{s.overview}</p>
      <h3>주요 내용</h3>
      <ol className="points">
        {s.key_points.map((p, i) => (
          <li key={i}>
            <strong className="point-title">{p.title}</strong>
            <span> — <Highlighted text={p.description} keywords={doc.keywords} mode="bold" /></span>
          </li>
        ))}
      </ol>
      {s.conclusion && <>
        <h3>결론</h3>
        <p>{s.conclusion}</p>
      </>}
      <div className="actions">
        <button className="btn" disabled={busy !== null} onClick={() => download('txt')}>
          {busy === 'txt' ? '받는 중…' : '.txt 다운로드'}
        </button>
        <button className="btn" disabled={busy !== null} onClick={() => download('pdf')}>
          {busy === 'pdf' ? '받는 중…' : '.pdf 다운로드'}
        </button>
        <span className="spacer" />
        <button className="btn primary" onClick={onNew}>새 문서 요약</button>
      </div>
      {error && <div className="err">{error}</div>}
      <div className="muted small">굵은 글씨 = 핵심 키워드 · 결과는 저장되어 '문서 목록'에서 다시 열 수 있습니다.</div>
    </div>
  )
}
