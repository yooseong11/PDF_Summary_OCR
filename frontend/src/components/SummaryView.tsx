// SCR-03 요약 결과: 문서 정보 · 개요 · 핵심 내용(키워드 굵게) · 구간별 요약(요약 방식 '구간별') · 맺음 문단(결론, 소제목 없음) · 다운로드 · 새 문서 요약
import { useState } from 'react'
import { api, toApiError } from '../api/client'
import type { DocumentDetail } from '../api/types'
import { docInfoLine } from '../lib/format'
import { MODE_LABEL } from '../messages'
import { Highlighted } from './Highlighted'
import { IndexStatusRow } from './IndexStatusRow'
import { SectionPager } from './SectionPager'

export function SummaryView({ doc, onNew }: { doc: DocumentDetail; onNew: () => void }) {
  const [busy, setBusy] = useState<'txt' | 'pdf' | null>(null)
  const [error, setError] = useState<string | null>(null)
  const s = doc.summary!
  const download = async (fmt: 'txt' | 'pdf') => {
    setBusy(fmt); setError(null)
    try {
      await api.download(doc.document_id, fmt, doc.file_name, s.mode)   // 보고 있는 방식의 결과
    } catch (e) {
      setError(toApiError(e).message)
    } finally {
      setBusy(null)
    }
  }
  return (
    <div className="summary">
      <div className="doc-info">{docInfoLine(doc)}</div>
      <IndexStatusRow key={doc.document_id} documentId={doc.document_id} status={doc.index_status} error={doc.index_error} />
      {(doc.modes?.length ?? 0) > 1 && (
        <div className="muted small saved-modes">
          저장된 결과: {doc.modes!.map((m) => (m === s.mode ? `${MODE_LABEL[m]}(보는 중)` : MODE_LABEL[m])).join(' · ')}
          {' — 위 요약 방식을 바꾸면 다른 결과를 봅니다'}
        </div>
      )}
      <h3>개요</h3>
      <p>{s.overview}</p>
      <h3>핵심 내용</h3>
      <ol className="points">
        {s.key_points.map((p, i) => (
          <li key={i}>
            <strong className="point-title">{p.title}</strong>
            <span> — <Highlighted text={p.description} keywords={doc.keywords} mode="bold" /></span>
          </li>
        ))}
      </ol>
      {s.mode === 'sections' && (
        <>
          <h3>구간별 요약 <span className="muted small">{s.sections?.length ? `${s.sections.length}개 구간` : ''}</span></h3>
          {s.sections?.length ? (
            <SectionPager key={doc.document_id} sections={s.sections} keywords={doc.keywords} />
          ) : (
            <p className="muted">문서가 짧거나 나눌 만한 내용 구간을 찾지 못해 전체 요약만 만들었습니다.</p>
          )}
        </>
      )}
      {s.conclusion && <p className="conclusion">{s.conclusion}</p>}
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
