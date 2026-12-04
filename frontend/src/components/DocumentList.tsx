// SCR-05 문서 목록: 검색 아일랜드(헤더) + 표 + 페이지네이션 아일랜드(하단). 데이터·삭제는 App이 내려준다
// v0.22: 행 = 요약 결과(문서 × 요약 방식). 기본·구간별 결과가 따로 남고, 결과마다 삭제 (마지막 결과면 업로드 파일까지)
import { Fragment, useLayoutEffect, useRef, useState } from 'react'
import type { JobInfo, SummaryMode } from '../api/types'
import { INDEX_TAG, MODE_LABEL, MSG } from '../messages'
import { shortTime } from '../lib/format'
import { isPillJob, jobBadge, waitList } from '../lib/jobs'
import { listRowKey, type ListRow } from '../lib/list'
import type { SearchMode } from '../lib/seg'

interface Props {
  rows: ListRow[] | null
  mode: SearchMode
  page: number
  pages: number
  total: number
  loading: boolean
  error: string | null
  note: string | null
  deletingKey: string | null
  jobsByDoc?: Map<number, JobInfo[]>
  /** 지금 작업중인 파일 (문서 미연결 포함). 목록에 행으로 함께 보여준다 */
  activeJobs?: JobInfo[]
  onRemove: (r: ListRow) => void
  reindexingId: number | null                 // 다시 색인 중인 문서 (v0.26)
  onReindex: (r: ListRow) => void
  onOpen: (id: number, name: string, mode?: SummaryMode | null) => void
  onOpenJob?: (job: JobInfo) => void
  onPage: (p: number) => void
}

/** 작업 생성 시각(초) → 'MM-DD HH:MM' (목록의 업로드 시각과 같은 모양) */
function jobTime(createdAt: number): string {
  const d = new Date(createdAt * 1000)
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  const hh = String(d.getHours()).padStart(2, '0')
  const mi = String(d.getMinutes()).padStart(2, '0')
  return `${mm}-${dd} ${hh}:${mi}`
}

/** 표에 그릴 한 줄: 작업중 행 + 서버 행을 서버와 같은 순서(최근 활동순)로 섞는다 */
type DisplayItem =
  | { kind: 'job'; job: JobInfo; time: number }
  | { kind: 'row'; row: ListRow; time: number }

export function DocumentList({ rows, mode, page, pages, total, loading, error, note, deletingKey, jobsByDoc, activeJobs, onRemove, reindexingId, onReindex, onOpen, onOpenJob, onPage }: Props) {
  // 아직 문서 행이 없는 진행중 작업 (미연결 업로드 + 목록 새로고침 전). 서버와 같은
  // 최근 활동순으로 섞어서 보여준다 (별도 박스 없이 표시만 붙임)
  const rowIds = new Set((rows ?? []).map((r) => r.document_id))
  const extraJobs = (activeJobs ?? []).filter((j) =>
    isPillJob(j) && (j.document_id == null || !rowIds.has(j.document_id)))
  const items: DisplayItem[] = [
    ...extraJobs.map((job): DisplayItem => ({ kind: 'job', job, time: job.created_at * 1000 })),
    ...(rows ?? []).map((row): DisplayItem => ({
      kind: 'row', row, time: Date.parse(row.summarized_at ?? row.created_at),
    })),
  ].sort((a, b) => b.time - a.time)   // 안정 정렬이라 동점이면 작업중 → 서버 순서 유지
  const window5 = Array.from({ length: pages }, (_, i) => i + 1).filter((n) => Math.abs(n - page) <= 2 || n === 1 || n === pages)

  // 페이지네이션 슬라이딩 인디케이터: 활성 번호의 실제 위치·크기를 재서 미끄러지게
  const pagesRef = useRef<HTMLDivElement>(null)
  const pageBtnRefs = useRef(new Map<number, HTMLButtonElement>())
  const [pagerThumb, setPagerThumb] = useState({ left: 0, width: 0 })
  useLayoutEffect(() => {
    const box = pagesRef.current
    const target = pageBtnRefs.current.get(page)
    if (!box || !target) return
    const update = () => setPagerThumb({ left: target.offsetLeft, width: target.offsetWidth })
    update()
    const ro = new ResizeObserver(update)
    ro.observe(box)
    return () => ro.disconnect()
  }, [page, pages, mode])

  return (
    <>
      <section className="card list-card">

      <table className="doc-table">
        <thead>
          <tr>
            <th>문서명</th><th>요약 방식</th>
            <th title="같은 파일을 여러 번 올리면 업로드마다 따로 저장됩니다 — 업로드 시각으로 구분">업로드</th>
            <th>요약</th>
            <th>대표 키워드</th><th className="num">유사도</th>
          </tr>
        </thead>
        <tbody key={`${mode}:${page}:${total}`}>
          {items.map((it, index) => {
            if (it.kind === 'job') {
              const j = it.job
              const queuedIdx = waitList(extraJobs).indexOf(j)
              return (
              <tr key={`job-${j.job_id}`} className="active-job"
                onClick={() => onOpenJob?.(j)}
                title="지금 작업중인 파일입니다. 클릭하면 따라갑니다">
                <td className="name">
                  <span className="name-row">
                    <span className={`job-dot ${j.status}`} aria-hidden="true" />
                    <span className="name-text">{j.file_name}</span>
                  </span>
                </td>
                <td className="mode-cell">
                  {j.mode ? <span className={`mode-tag ${j.mode}`}>{MODE_LABEL[j.mode]}</span>
                    : <span className="muted">-</span>}
                  <span className="mode-tag running" title="지금 작업중입니다">
                    {jobBadge(j, queuedIdx)}
                  </span>
                </td>
                <td className="time">{jobTime(j.created_at)}</td>
                <td className="time">-</td>
                <td className="muted">작업중</td>
                <td className="num">—</td>
              </tr>
              )
            }
            const r = it.row
            // 바로 위 행과 같은 업로드(문서)의 다른 결과면 묶음 표시 — 같은 이름의 다른 업로드와 구분
            // 작업중 행이 사이에 끼면 묶음을 끊는다 (헷갈리지 않게)
            const prev = items[index - 1]
            const sameUpload = mode === 'keyword' && prev?.kind === 'row' && prev.row.document_id === r.document_id
            return (
            <tr key={listRowKey(r)} className={sameUpload ? 'same-upload' : undefined}
              onClick={() => onOpen(r.document_id, r.file_name, r.mode)}
              title="클릭하면 저장된 요약 결과를 엽니다">
              <td className="name">
                <span className="name-row">
                  {sameUpload
                    ? <span className="muted" title="바로 위와 같은 업로드의 다른 요약 결과">└ 같은 업로드</span>
                    : <span className="name-text">{r.file_name}</span>}
                  {/* 유사 검색 색인 상태 (v0.26) — 문서 단위라 같은 업로드의 첫 행에만 */}
                  {mode === 'keyword' && !sameUpload && r.index_status && r.index_status !== 'ok' && (
                    <span className={`index-tag ${r.index_status}`} title={INDEX_TAG[r.index_status].title(r.index_error)}>
                      {INDEX_TAG[r.index_status].label}
                    </span>
                  )}
                  {mode === 'keyword' && !sameUpload && (r.index_status === 'failed' || r.index_status === 'missing') && (
                    <button type="button" className="btn sm reindex-btn" disabled={reindexingId !== null}
                      aria-label={`${r.file_name} 다시 색인`}
                      onClick={(e) => { e.stopPropagation(); onReindex(r) }}>
                      {reindexingId === r.document_id ? '색인 중…' : '다시 색인'}
                    </button>
                  )}
                  {mode === 'keyword' && (
                    <button type="button" className="row-del" disabled={deletingKey !== null}
                      aria-label={`${r.file_name} ${r.mode ? MODE_LABEL[r.mode] + ' 요약 결과' : '문서'} 삭제`}
                      title={deletingKey === listRowKey(r) ? '삭제 중…'
                        : r.mode && (r.doc_modes?.length ?? 0) > 1 ? '이 요약 결과만 삭제' : '삭제 (업로드 파일·원문까지)'}
                      onClick={(e) => { e.stopPropagation(); onRemove(r) }}>
                      <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
                        <path d="M4 7h16M9 7V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2m-9 0 1 12a1 1 0 0 0 1 1h6a1 1 0 0 0 1-1l1-12"
                          fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
                        <path d="M10 11v6M14 11v6" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
                      </svg>
                    </button>
                  )}
                </span>
              </td>
              <td className="mode-cell">{(() => {
                const live = jobsByDoc?.get(r.document_id)
                const jm = live?.find((j) => r.mode != null && j.mode === r.mode) ?? live?.[0]
                const queuedIdx = jm && live ? waitList(live).indexOf(jm) : -1
                return (<>
                  {r.mode ? <span className={`mode-tag ${r.mode}`}>{MODE_LABEL[r.mode]}</span>
                    : mode === 'keyword' ? <span className="muted">요약 전</span> : <span className="muted">최근 결과</span>}
                  {jm && (
                    <span className="mode-tag running"
                      title="진행중인 작업이 있습니다. 클릭하면 이어봅니다">
                      {jobBadge(jm, queuedIdx)}
                    </span>
                  )}
                </>)
              })()}</td>
              <td className="time">{shortTime(r.created_at)}</td>
              <td className="time">{r.summarized_at ? shortTime(r.summarized_at) : '-'}</td>
              <td className="muted">{r.keywords.slice(0, 3).join(' · ') || '-'}</td>
              <td className="num">{r.score === undefined ? '—' : r.score.toFixed(2)}</td>
            </tr>
            )
          })}
        </tbody>
      </table>
      {loading && <div className="muted center">불러오는 중…</div>}
      {!loading && (rows?.length ?? 0) === 0 && extraJobs.length === 0 && !error && <div className="empty-box">{MSG['MSG-06']}</div>}
      {error && <div className="err center">{error}</div>}
      {note && <div className="muted small center">{note}</div>}
      </section>
      {/* 유사 검색·1페이지뿐일 때도 같은 높이의 빈 자리를 남겨, 모드·페이지가 바뀌어도 카드 위치가 그대로 */}
      {!(mode === 'keyword' && pages > 1) && <div className="pager-island pager-placeholder" aria-hidden="true" />}
      {mode === 'keyword' && pages > 1 && (
        <div className="pager-island">
          <button type="button" className="pager-nav" disabled={page <= 1}
            onClick={() => onPage(page - 1)} aria-label="이전 페이지">‹</button>
          <div className="pager-pages" ref={pagesRef}>
            <span className="pager-thumb" aria-hidden="true"
              style={pagerThumb.width > 0 ? { left: pagerThumb.left, width: pagerThumb.width } : { opacity: 0 }} />
            {window5.map((n, i) => (
              <Fragment key={n}>
                {i > 0 && n - window5[i - 1] > 1 && <span className="pager-ellipsis">…</span>}
                <button
                  type="button"
                  ref={(el) => { if (el) pageBtnRefs.current.set(n, el); else pageBtnRefs.current.delete(n) }}
                  className={n === page ? 'active' : ''}
                  aria-current={n === page ? 'page' : undefined}
                  onClick={() => onPage(n)}>{n}</button>
              </Fragment>
            ))}
          </div>
          <button type="button" className="pager-nav" disabled={page >= pages}
            onClick={() => onPage(page + 1)} aria-label="다음 페이지">›</button>
        </div>
      )}
    </>
  )
}
