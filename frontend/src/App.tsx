// 화면 흐름 (화면 정의서 2장): SCR-01 업로드 → SCR-02 처리 중 → 성공: SCR-03/04 결과 · 실패: 오류 → 다시 시도
//                              SCR-05 문서 목록 → 저장된 결과 열기(다시 요약하지 않음)
import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, api, toApiError } from './api/client'
import type { ClientConfig, DocumentDetail, LlmChoice, ProcessingProgress } from './api/types'
import { DocumentList } from './components/DocumentList'
import { Header, type Tab } from './components/Header'
import { KeywordView } from './components/KeywordView'
import { ModelPanel } from './components/ModelPanel'
import { PdfPreview } from './components/PdfPreview'
import { ErrorState, Processing, type ExtractKind, type Stage } from './components/Processing'
import { Splitter } from './components/Splitter'
import { SummaryView } from './components/SummaryView'
import { UploadCard } from './components/UploadCard'
import { DEFAULT_EXTS, checkFile, isHwp, pdfName } from './lib/files'
import { HWP_UNAVAILABLE, MSG } from './messages'

// 미리보기 칸 폭 (Splitter) — 브라우저에 저장해 새로고침해도 유지
const PREVIEW_DEFAULT = 380
const PREVIEW_MIN = 240
const RESULT_MIN = 420            // 오른쪽 결과 영역 최소 폭
const PREVIEW_KEY = 'pdfbrief.previewWidth'

function savedPreviewWidth(): number {
  const v = Number(localStorage.getItem(PREVIEW_KEY))
  return Number.isFinite(v) && v >= PREVIEW_MIN ? v : PREVIEW_DEFAULT
}

/** crypto.randomUUID 는 https·localhost 에서만 있다. 내부망 IP(http)로 열어도 동작하도록 대체값을 둔다. */
function newJobId(): string {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

type Job =
  | { stage: 'idle'; docId?: number }                                     // docId: 목록에서 연 '요약 전' 문서
  | { stage: Stage; jobId: string; progress?: ProcessingProgress; docId?: number; uploadPct: number; startedAt: number }
  | { stage: 'error'; docId?: number; error: ApiError }
  | { stage: 'done'; docId: number }

export default function App() {
  const [tab, setTab] = useState<Tab>('upload')
  const [cfg, setCfg] = useState<ClientConfig | null>(null)
  const [cfgError, setCfgError] = useState<string | null>(null)
  const [file, setFile] = useState<File | null>(null)
  const [fileError, setFileError] = useState<string | null>(null)
  const [preview, setPreview] = useState({ pages: 1, needsOcr: false })
  const [converted, setConverted] = useState<File | null>(null)   // HWP 를 변환한 PDF (업로드 후 미리보기용)
  const [llm, setLlm] = useState<LlmChoice>('local')
  const [job, setJob] = useState<Job>({ stage: 'idle' })
  const [result, setResult] = useState<DocumentDetail | null>(null)
  const [resultTab, setResultTab] = useState<'summary' | 'keywords'>('summary')
  const [toast, setToast] = useState<string | null>(null)
  const [previewW, setPreviewW] = useState(savedPreviewWidth)
  const [maxPreviewW, setMaxPreviewW] = useState(900)
  const workspace = useRef<HTMLDivElement>(null)

  // 창 크기에 따라 미리보기 최대 폭 = 작업 영역 - 결과 영역 최소 폭
  useEffect(() => {
    const el = workspace.current
    if (!el) return
    const ro = new ResizeObserver(() => setMaxPreviewW(Math.max(PREVIEW_MIN, el.clientWidth - RESULT_MIN - 16)))
    ro.observe(el)
    return () => ro.disconnect()
  }, [tab])
  const changePreviewW = (w: number) => {
    setPreviewW(w)
    localStorage.setItem(PREVIEW_KEY, String(w))
  }
  const shownPreviewW = Math.min(previewW, maxPreviewW)

  const loadConfig = useCallback(() => {
    api.config().then((c) => { setCfg(c); setCfgError(null) }).catch((e) => setCfgError(toApiError(e).message))
  }, [])
  useEffect(loadConfig, [loadConfig])

  const busy = job.stage === 'uploading' || job.stage === 'extracting' || job.stage === 'summarizing'
  const activeJobId = busy && 'jobId' in job ? job.jobId : null
  useEffect(() => {
    if (!activeJobId) return
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    let failures = 0
    const poll = async () => {
      try {
        const progress = await api.progress(activeJobId, controller.signal)
        failures = 0
        if (!controller.signal.aborted) setJob((j) =>
          'jobId' in j && j.jobId === activeJobId ? { ...j, progress } : j)
      } catch { failures += 1 /* 진행 조회 실패는 본 작업의 성공·실패에 영향을 주지 않는다. */ }
      // 실패가 이어지면 0.7초 → 1.4 → 2.8 … 최대 10초까지 간격을 늘린다
      if (!controller.signal.aborted) timer = setTimeout(poll, Math.min(700 * 2 ** failures, 10_000))
    }
    void poll()
    return () => { controller.abort(); clearTimeout(timer) }
  }, [activeJobId])
  const allowed = cfg?.allowed_exts ?? DEFAULT_EXTS
  const maxMb = cfg?.max_upload_mb ?? 20
  const timeoutS = cfg?.ai_timeout_s ?? 600

  const chooseFile = (f: File) => {
    // 고르는 즉시 형식·크기 검사 (MSG-01/02). HWP 는 서버에 변환기가 없으면 미리 막는다
    const err = checkFile(f, allowed, maxMb) ?? (isHwp(f) && cfg?.hwp?.available === false ? HWP_UNAVAILABLE : null)
    setFileError(err)
    setFile(err ? null : f)
    setConverted(null)
    setResult(null)
    setJob({ stage: 'idle' })
    setResultTab('summary')
  }

  /** 요약하기 / 다시 시도. summaryOnly: 업로드가 이미 끝났으면 IF-02 만 다시 */
  const run = async (summaryOnly: boolean) => {
    let docId = summaryOnly ? job.docId : undefined
    const startedAt = Date.now()
    try {
      const jobId = newJobId()
      if (docId === undefined) {
        if (!file) return
        setJob({ stage: 'uploading', jobId, uploadPct: 0, startedAt })
        const up = await api.upload(file, {
          jobId,
          timeoutMs: (timeoutS * Math.max(1, preview.pages) + 60) * 1000,
          onProgress: (pct) => setJob((j) => (j.stage === 'uploading' ? { ...j, uploadPct: pct } : j)),
          onUploaded: () => setJob((j) => (j.stage === 'uploading' ? { ...j, stage: 'extracting' } : j)),
        })
        docId = up.document_id
        if (isHwp(file)) {                                   // 변환 PDF 로 미리보기 교체 (실패해도 요약은 계속)
          api.original(up.document_id, pdfName(file.name)).then(setConverted).catch(() => undefined)
        }
      }
      const id = docId
      setJob({ stage: 'summarizing', jobId, docId: id, uploadPct: 100, startedAt })
      await api.summarize(id, llm, { jobId, timeoutMs: (timeoutS * 3 + 60) * 1000 })
      const detail = await api.detail(id)
      setResult(detail)
      setResultTab('summary')
      setJob({ stage: 'done', docId: id })
      setToast(MSG['MSG-08'])
      setTimeout(() => setToast(null), 2500)
    } catch (e) {
      setJob({ stage: 'error', docId, error: toApiError(e, docId === undefined ? 'MSG-03' : 'MSG-04') })
    }
  }

  /** 제목 클릭 → 홈(요약하기 첫 화면). 처리 중이면 진행 상태를 잃지 않게 탭만 이동 */
  const goHome = () => {
    setTab('upload')
    if (!busy) reset()
  }

  const reset = () => {
    setFile(null); setConverted(null); setFileError(null); setResult(null); setJob({ stage: 'idle' }); setResultTab('summary')
  }

  /** 문서 목록에서 열기: 저장된 결과를 불러온다 (다시 요약하지 않음) */
  const openSaved = async (id: number, name: string) => {
    setTab('upload')
    setFileError(null)
    try {
      const detail = await api.detail(id)
      setResult(detail.summary ? detail : null)
      setJob(detail.summary ? { stage: 'done', docId: id } : { stage: 'idle', docId: id })
      setResultTab('summary')
      // 원본 미리보기 (HWP 는 백엔드가 변환 PDF 를 준다). 실패해도 결과는 보임
      setConverted(null)
      api.original(id, isHwp({ name }) ? pdfName(name) : name).then(setFile).catch(() => setFile(null))
    } catch (e) {
      setJob({ stage: 'error', error: toApiError(e) })
    }
  }

  const previewFile = converted ?? file
  // PDF 는 미리보기에서 쪽수를 알 수 있으므로 상한을 넘으면 올리기 전에 알린다 (HWP 는 변환 후 서버가 알림)
  const maxPages = cfg?.max_pages ?? 300
  const pageLimitError = file && !converted && preview.pages > maxPages
    ? `문서가 너무 깁니다 (${preview.pages}쪽). ${maxPages}쪽 이하 문서만 처리할 수 있습니다.` : null
  const shownFileError = fileError ?? pageLimitError
  const extractKind: ExtractKind = file && isHwp(file) ? 'hwp' : preview.needsOcr ? 'ocr' : 'text'

  const canSubmit = !busy && (!!file || job.docId !== undefined) && !shownFileError && job.stage !== 'done'
  const blockedReason = busy ? '처리 중입니다' : job.stage === 'done' ? "이미 요약했습니다. '새 문서 요약'으로 새로 시작하세요"
    : !file && job.docId === undefined ? '파일을 먼저 선택하세요' : shownFileError ? '선택한 파일을 사용할 수 없습니다' : null

  return (
    <div className="app">
      <Header tab={tab} onTab={setTab} onHome={goHome} fakeMode={cfg?.ai.mode === 'fake'}
        homeTitle={busy ? '처리 중에는 요약하기 화면으로 이동만 합니다' : '처음 화면으로'} />
      {cfgError && (
        <div className="banner err">{cfgError} <button className="btn sm" onClick={loadConfig}>다시 연결</button></div>
      )}
      {toast && <div className="toast">{toast}</div>}
      <ModelPanel cfg={cfg} onRefresh={loadConfig} />

      {tab === 'list' ? (
        <DocumentList onOpen={openSaved} />
      ) : (
        <>
          <UploadCard
            file={file} fileError={shownFileError} accept={allowed} llm={llm} llmStates={cfg?.ai.llm ?? null}
            busy={busy} canSubmit={canSubmit} submitBlockedReason={blockedReason}
            onFile={chooseFile} onLlm={setLlm}
            // 업로드가 끝난 문서(목록에서 연 요약 전 문서, 요약 실패 후 모델을 바꾼 경우)는 요약(IF-02)만 다시
            onSubmit={() => run(job.docId !== undefined && (job.stage === 'idle' || job.stage === 'error'))}
          />
          <div className="workspace" ref={workspace} style={{ gridTemplateColumns: `${shownPreviewW}px 16px minmax(0, 1fr)` }}>
            <aside className="card preview-card">
              <PdfPreview key={previewFile ? `${previewFile.name}:${previewFile.size}:${previewFile.lastModified}` : 'none'}
                file={previewFile} onInfo={converted ? undefined : setPreview} />
            </aside>
            <Splitter width={shownPreviewW} min={PREVIEW_MIN} max={maxPreviewW} defaultWidth={PREVIEW_DEFAULT} onChange={changePreviewW} />
            <main className="card result-card">
              {job.stage === 'idle' && !result && (
                <div className="placeholder">
                  {job.docId !== undefined ? '아직 요약하지 않은 문서입니다. 요약하기를 누르세요.'
                    : '파일을 선택하고 요약하기를 누르면 여기에 결과가 나옵니다.'}
                </div>
              )}
              {(job.stage === 'uploading' || job.stage === 'extracting' || job.stage === 'summarizing') && (
                <Processing progress={job.progress} stage={job.stage} uploadPct={job.uploadPct} extractKind={extractKind} startedAt={job.startedAt} />
              )}
              {job.stage === 'error' && <ErrorState error={job.error} onRetry={() => run(job.docId !== undefined)} />}
              {job.stage === 'done' && result && (
                <>
                  <div className="result-tabs">
                    <button className={resultTab === 'summary' ? 'active' : ''} onClick={() => setResultTab('summary')}>요약</button>
                    <button className={resultTab === 'keywords' ? 'active' : ''} onClick={() => setResultTab('keywords')}>키워드</button>
                  </div>
                  {resultTab === 'summary' ? <SummaryView doc={result} onNew={reset} /> : <KeywordView doc={result} />}
                </>
              )}
            </main>
          </div>
        </>
      )}
    </div>
  )
}
