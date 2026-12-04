// 결과 화면의 "비슷한 문서" 탭: 탭을 처음 열 때 한 번 찾는다 (임베딩 호출이 있어 탭을 열기 전에는 하지 않음).
// 계속 마운트해 두고 active 로만 보이게 해서, 다른 탭을 갔다 와도 다시 호출하지 않는다.
import { useEffect, useRef, useState } from 'react'
import { api, toApiError } from '../api/client'
import type { DocumentDetail, SimilarItem } from '../api/types'
import { useAppContext } from '../context/AppContext'
import { pickSimilarDocs } from '../lib/similar'
import { similarCoverageNote } from '../messages'

type State =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'done'; items: SimilarItem[]; note: string | null }
  | { status: 'error'; message: string }

export function SimilarDocuments({ doc, active }: { doc: DocumentDetail; active: boolean }) {
  const { openSaved } = useAppContext()
  const [state, setState] = useState<State>({ status: 'idle' })
  const request = useRef(0)                             // 다시 찾기를 누르면 이전 요청의 늦은 응답은 버린다
  const alive = useRef(false)                           // 화면을 떠났으면 응답을 버린다 (StrictMode 의 가짜 언마운트에도 안전)
  const started = useRef(false)                         // 탭을 처음 열 때 한 번만 찾는다
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])

  const find = async () => {
    const mine = ++request.current
    setState({ status: 'loading' })
    try {
      const r = await api.similarTo(doc.document_id)
      if (!alive.current || mine !== request.current) return
      setState({
        status: 'done',
        items: pickSimilarDocs(r.items, doc.file_name),
        note: similarCoverageNote(r.summarized_documents ?? 0, r.indexed_documents, r.failed_documents ?? 0),
      })
    } catch (e) {
      if (!alive.current || mine !== request.current) return
      setState({ status: 'error', message: toApiError(e).message })
    }
  }

  useEffect(() => {
    if (!active || started.current) return
    started.current = true
    void find()
  // eslint-disable-next-line react-hooks/exhaustive-deps -- 탭이 처음 열릴 때만
  }, [active])

  return (
    <section className="similar-docs" aria-label="비슷한 문서" hidden={!active}>
      <div className="similar-head">
        <span className="muted small">이 문서와 내용이 비슷한 문서입니다 (유사도 높은 순)</span>
        <button type="button" className="btn sm" disabled={state.status === 'loading'} onClick={find}>
          {state.status === 'loading' ? '찾는 중…' : '다시 찾기'}
        </button>
      </div>
      {state.status === 'loading' && <div className="muted small">비슷한 문서를 찾는 중…</div>}
      {state.status === 'error' && <div className="err small">{state.message}</div>}
      {state.status === 'done' && (
        state.items.length === 0
          ? <div className="muted small">비슷한 문서가 없습니다.</div>
          : (
            <ul className="similar-list">
              {state.items.map((it) => (
                <li key={it.document_id}>
                  <button type="button" className="similar-item" onClick={() => openSaved(it.document_id, it.file_name)}
                    title="클릭하면 저장된 요약 결과를 엽니다">
                    <span className="name-text">{it.file_name}</span>
                    <span className="muted small similar-kw">{it.keywords.slice(0, 3).join(' · ')}</span>
                    <span className="num similar-score" title="내용이 비슷할수록 1에 가깝습니다">{it.score.toFixed(2)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )
      )}
      {state.status === 'done' && state.note && <div className="muted small">{state.note}</div>}
    </section>
  )
}
