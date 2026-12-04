// 문서 화면의 유사 검색 색인 상태 + 다시 색인 (문서 단위). 정상(ok)·요약 전이면 아무것도 그리지 않는다
import { useState } from 'react'
import { api, toApiError } from '../api/client'
import type { IndexStatus } from '../api/types'
import { INDEX_TAG } from '../messages'

interface Props {
  documentId: number
  status: IndexStatus | null | undefined
  error?: string | null
  /** 다시 색인이 끝나면 상태를 새로 읽어오게 (부모가 문서 상세를 갱신) */
  onDone?: () => void
}

export function IndexStatusRow({ documentId, status, error, onDone }: Props) {
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [fixed, setFixed] = useState(false)
  if (fixed) return msg ? <div className="muted small index-row">{msg}</div> : null
  if (!status || status === 'ok') return null
  const tag = INDEX_TAG[status]
  const run = async () => {
    setBusy(true); setMsg(null)
    try {
      const res = await api.reindex(documentId)
      if (res.failed.length) setMsg(`다시 색인 실패: ${res.failed[0].error}`)
      else { setMsg('다시 색인했습니다. 이제 유사 문서 검색에 나옵니다.'); setFixed(true); onDone?.() }
    } catch (e) {
      setMsg(toApiError(e).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="index-row">
      <span className={`index-tag ${status}`} title={tag.title(error)}>{tag.label}</span>
      <span className="muted small">{status === 'pending' ? '색인을 만드는 중입니다.' : '유사 문서 검색에서 빠져 있습니다.'}</span>
      {status !== 'pending' && (
        <button type="button" className="btn sm reindex-btn" disabled={busy} onClick={run}>
          {busy ? '색인 중…' : '다시 색인'}
        </button>
      )}
      {msg && <span className="err small">{msg}</span>}
    </div>
  )
}
