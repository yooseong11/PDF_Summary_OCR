// 결과 화면의 "질문하기" 탭: 열린 문서 하나를 근거로 묻고 답한다 (ADR 0006).
// 대화는 화면에만 둔다 (서버·DB 에 저장하지 않음). SimilarDocuments 처럼 계속 마운트해 두어 탭을 오가도 유지되고,
// key={document_id} 로 문서가 바뀌면 처음부터 시작한다.
import { useEffect, useRef, useState } from 'react'
import { api, toApiError } from '../api/client'
import type { AskCitation, AskResponse, DocumentDetail } from '../api/types'
import { useAppContext } from '../context/AppContext'
import { blockId } from '../lib/blocks'
import { ASK_FAILED, ASK_PARTIAL_LABEL } from '../messages'

const HISTORY_CLIP = 400                                   // 서버가 프롬프트에 넣는 길이와 같게 (긴 답변 때문에 다음 질문이 거절되지 않게)

interface Turn { q: string; a: string; citations: AskCitation[]; mode: AskResponse['mode']; note?: string | null }

function CompletedTurn({ turn, onCitation }: { turn: Turn; onCitation: (citation: AskCitation) => void }) {
  return (
    <div className="ask-turn">
      <div className="ask-q">{turn.q}</div>
      <div className="ask-a">
        <div className="ask-text">{turn.a}</div>
        {turn.note && <div className="muted small">{turn.note}</div>}
        {turn.citations.length > 0 && (
          <div className="ask-cites" aria-label="근거 쪽">
            <span className="muted small">근거{turn.mode === 'partial' ? ` (${ASK_PARTIAL_LABEL})` : ''}</span>
            {turn.citations.map((c) => (
              <button type="button" key={c.page_no} className="ask-cite"
                title={`${c.block_index == null ? '미리보기 쪽으로 이동' : '원문 위치로 이동'}\n${c.excerpt}`} onClick={() => onCitation(c)}>
                p.{c.page_no}
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

export function AskPanel({ doc, active }: { doc: DocumentDetail; active: boolean }) {
  const { setPreviewPageRequest, setBlockNavigation, setSourceBlock, setResultTab } = useAppContext()
  const [turns, setTurns] = useState<Turn[]>([])
  const [pending, setPending] = useState<{ q: string; text: string } | null>(null)   // 생성 중인 질문과 지금까지의 답
  const [error, setError] = useState<string | null>(null)
  const [input, setInput] = useState('')
  const abort = useRef<AbortController | null>(null)
  const request = useRef(0)                                // 취소·재질문 뒤 늦게 오는 응답은 버린다
  const bottom = useRef<HTMLDivElement>(null)
  const field = useRef<HTMLTextAreaElement>(null)

  useEffect(() => () => abort.current?.abort(), [])        // 화면을 떠나면 진행 중인 질문을 취소 (서버 계산도 멈춘다)
  useEffect(() => { bottom.current?.scrollIntoView?.({ block: 'end' }) }, [turns, pending, active])
  useEffect(() => {                                        // 입력 길이에 맞춰 높이를 늘린다 (CSS max-height 까지)
    const el = field.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${el.scrollHeight}px`
  }, [input, active])

  const send = async (question: string) => {
    const q = question.trim()
    if (!q || pending) return
    const mine = ++request.current
    const controller = new AbortController()
    abort.current = controller
    setError(null)
    setInput('')
    setPending({ q, text: '' })
    try {
      const r = await api.ask(doc.document_id, q, turns.slice(-2).map(({ q: tq, a }) => ({ q: tq.slice(0, HISTORY_CLIP), a: a.slice(0, HISTORY_CLIP) })), {
        signal: controller.signal,
        onDelta: (t) => { if (mine === request.current) setPending((p) => (p ? { ...p, text: p.text + t } : p)) },
      })
      if (mine !== request.current) return
      setTurns((all) => [...all, { q, a: r.answer, citations: r.citations, mode: r.mode, note: r.note }])
    } catch (e) {
      if (mine !== request.current) return
      const err = toApiError(e)
      if (err.code === 'CANCELED') setInput(q)               // 사용자가 멈춤 → 질문을 입력창에 돌려준다
      else {
        setError(err.msgId === 'MSG-04' ? ASK_FAILED : err.message)
        setInput(q)
      }
    } finally {
      if (mine === request.current) { setPending(null); abort.current = null }
    }
  }

  // 근거 칩: 미리보기를 그 쪽으로 넘기고, 블록까지 알면 원문 탭을 열어 그 블록으로 스크롤한다 (미리보기에서는 상자 강조, 원문에서는 이동한 블록을 잠깐 강조)
  const goCitation = (c: AskCitation) => {
    setPreviewPageRequest((r) => ({ page: c.page_no, seq: (r?.seq ?? 0) + 1 }))
    if (c.block_index == null) return
    const ref = { page: c.page_no, index: c.block_index }
    setSourceBlock(ref)
    setBlockNavigation({ id: blockId(doc.document_id, ref) })
    setResultTab('keywords')
  }

  return (
    <section className="ask-panel" aria-label="질문하기" hidden={!active}>
      <div className="muted small">이 문서의 내용만 근거로 답합니다. 대화는 저장되지 않고, 화면을 닫거나 다른 문서를 열면 사라집니다.</div>
      <div className="ask-log" role="log" aria-live="polite">
        {turns.length === 0 && !pending && <div className="muted small ask-empty">예: “이 문서의 핵심 결정 사항은 무엇인가요?”</div>}
        {turns.map((t, i) => (
          <CompletedTurn key={i} turn={t} onCitation={goCitation} />
        ))}
        {pending && (
          <div className="ask-turn">
            <div className="ask-q">{pending.q}</div>
            <div className="ask-a"><div className="ask-text">{pending.text || <span className="muted">답변 만드는 중…</span>}</div></div>
          </div>
        )}
        <div ref={bottom} />
      </div>
      {error && <div className="err small" role="alert">{error}</div>}
      <form className="ask-form" onSubmit={(e) => { e.preventDefault(); void send(input) }}>
        <div className="ask-box">
          <textarea ref={field} value={input} rows={1} maxLength={500} placeholder="문서에 대해 물어보세요"
            aria-label="질문 입력" disabled={!!pending}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(input) } }} />
          {pending
            ? <button type="button" className="ask-send stop" onClick={() => abort.current?.abort()} aria-label="멈추기" title="멈추기">■</button>
            : <button type="submit" className="ask-send" disabled={!input.trim()} aria-label="질문하기" title="질문하기 (Enter)">↑</button>}
        </div>
        <div className="ask-hint muted small">Enter 전송 · Shift+Enter 줄바꿈{input.length > 400 && <span className="num"> · {input.length}/500</span>}</div>
      </form>
    </section>
  )
}
