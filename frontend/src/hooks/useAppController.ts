import { useCallback, useEffect, useEffectEvent, useRef, useState } from 'react'
import { ApiError, api, toApiError } from '../api/client'
import type { ClientConfig, DocumentDetail, JobInfo, SummaryMode } from '../api/types'
import { useJobDraft } from '../lib/useJobDraft'
import { useJobs, waitForJob, waitForJobLink } from '../lib/useJobs'
import { findActiveJob, isFollowableJob, isPillJob, jobsByDoc, jobsSnapshotDiff, waitIndex } from '../lib/jobs'
import type { ExtractProgress } from '../lib/progress'
import { listRowKey, type ListRow } from '../lib/list'
import { useLocation, useNavigate } from 'react-router-dom'
import { documentUrl, parseRoute } from '../routes'
import { type ExtractKind, type Stage } from '../components/Processing'
import { DEFAULT_EXTS, checkFile, isHwp, isOffice, pdfName } from '../lib/files'
import type { SearchMode } from '../lib/seg'
import { HWP_UNAVAILABLE, OFFICE_UNAVAILABLE, MSG, MODE_LABEL, deleteConfirm, similarCoverageNote } from '../messages'
import { shortTime } from '../lib/format'
// 화면 흐름 (화면 정의서 2장): SCR-01 업로드 → SCR-02 처리 중 → 성공: SCR-03/04 결과 · 실패: 오류 → 다시 시도
//                              SCR-05 문서 목록 → 저장된 결과 열기(다시 요약하지 않음)

type Job =
  | { stage: 'idle'; docId?: number }                                     // docId: 목록에서 연 '요약 전' 문서
  | { stage: 'loading' }                                                 // 저장 문서 상세 조회 중에는 이전 문서 ID를 보유하지 않음
  | { stage: Stage; docId?: number; jobId?: string; uploadPct: number; startedAt: number; progress?: ExtractProgress }
  | { stage: 'error'; docId?: number; error: ApiError }
  | { stage: 'done'; docId: number }

export function useAppController() {
  const location = useLocation()
  const navigate = useNavigate()
  const route = parseRoute(location.pathname, location.search)
  const tab: 'list' | 'upload' = route.kind === 'list' ? 'list' : 'upload'
  // 이미 화면에 연 문서의 URL 갱신은 재조회로 진행 상태를 지우지 않는다.
  const handledUrl = useRef<string | null>(null)
  const showDocumentUrl = (id: number, mode: SummaryMode, replace = false) => {
    const url = documentUrl(id, mode)
    if (location.pathname + location.search === url) return
    handledUrl.current = url
    void navigate(url, { replace })
  }
  const setTab = (next: 'upload' | 'list') => {
    const url = next === 'list' ? '/documents' : '/'
    if (url !== location.pathname + location.search) handledUrl.current = url
    void navigate(url)
  }
  const [cfg, setCfg] = useState<ClientConfig | null>(null)
  const [cfgError, setCfgError] = useState<string | null>(null)
  const [file, setFile] = useState<File | null>(null)
  const [fileError, setFileError] = useState<string | null>(null)
  const [previewRequest, setPreviewRequest] = useState<{ status: 'idle' | 'loading' } | { status: 'error'; message: string }>({ status: 'idle' })
  const savedRequest = useRef(0)
  const [preview, setPreview] = useState({ pages: 1, needsOcr: false })
  const [converted, setConverted] = useState<File | null>(null)   // HWP 를 변환한 PDF (업로드 후 미리보기용)
  const [summaryMode, setSummaryMode] = useState<SummaryMode>('default')       // 요약 방식: 기본 / 구간별
  const [job, setJob] = useState<Job>({ stage: 'idle' })
  const [result, setResult] = useState<DocumentDetail | null>(null)
  const [modeLoading, setModeLoading] = useState(false)                       // 저장된 다른 방식 결과로 바꾸는 중
  const [resultTab, setResultTab] = useState<'summary' | 'keywords'>('summary')
  const [hoveredBlock, setHoveredBlock] = useState<string | null>(null)
  const [blockNavigation, setBlockNavigation] = useState<{ id: string } | null>(null)
  const [toast, setToast] = useState<string | null>(null)
  // SCR-05 문서 목록 검색 상태: 검색 아일랜드(헤더)와 목록 표가 공유
  const [listQ, setListQ] = useState('')
  const [listMode, setListMode] = useState<SearchMode>('keyword')
  const [listRows, setListRows] = useState<ListRow[] | null>(null)
  const [listPage, setListPage] = useState(1)
  const [listTotal, setListTotal] = useState(0)
  const [listSize, setListSize] = useState(10)
  const [listLoading, setListLoading] = useState(false)
  const [listError, setListError] = useState<string | null>(null)
  const [listNote, setListNote] = useState<string | null>(null)
  const [deletingKey, setDeletingKey] = useState<string | null>(null)       // 목록에서 삭제 중인 행 key
  // 요약 작업 실시간 구독 (WCS 대기열·이어보기). WS 끊김 시 run/openSaved 의 폴백 폴링이 이어받는다
  const { jobs: liveJobs, totalActive, connected: jobsConnected } = useJobs()
  const shownTotal = totalActive
  const liveByDoc = jobsByDoc(liveJobs)
  const [reindexingId, setReindexingId] = useState<number | null>(null)     // 목록에서 다시 색인 중인 문서 (v0.26)
  const clearBlockLink = () => { setBlockNavigation(null); setHoveredBlock(null) }

  /** 진행중 작업을 화면에 이어붙인다 (목록·알약에서 선택 시). 완료되면 결과 로드 (WS 대기) */
  const followJob = async (j0: JobInfo) => {
    const docId = j0.document_id
    if (docId == null) return                // 문서 미연결(업로드·추출중)은 followUploading 이 맡는다 (openJob 참고)
    const request = ++savedRequest.current   // 이전 이어보기·실행의 늦은 응답을 무효화
    setSummaryMode(j0.mode)                  // 따라간 작업의 방식으로 맞춘다 (진행 표시·결과 일관)
    showDocumentUrl(docId, j0.mode)
    clearBlockLink()
    setModeLoading(false)
    setFileError(null)
    setResult(null)
    setResultTab('summary')
    // 미리보기를 먼저 비운다 (이전 문서 잔상이 남지 않게). 원본은 요약과 병렬로 불러온다
    setPreviewRequest({ status: 'loading' })
    setFile(null)
    setConverted(null)
    setJob({ stage: 'summarizing', docId, jobId: j0.job_id, uploadPct: 100, startedAt: Date.now() })
    const office = isHwp({ name: j0.file_name }) || isOffice({ name: j0.file_name })
    void api.original(docId, office ? pdfName(j0.file_name) : j0.file_name).then(
      (original) => {
        if (request !== savedRequest.current) return
        if (office) setConverted(original)
        setFile(original)
        setPreviewRequest({ status: 'idle' })
      },
      (e) => {
        if (request !== savedRequest.current) return
        const error = toApiError(e)
        setPreviewRequest({ status: 'error', message: error.code === 'HTTP_404' || error.code === 'NOT_FOUND'
          ? '원본 파일을 찾을 수 없습니다' : '원본 파일을 불러오지 못했습니다. 잠시 후 다시 열어 주세요.' })
      })
    try {
      const j = j0.status === 'done' || j0.status === 'failed' ? j0 : await waitForJob(j0.job_id, (timeoutS * 10 + 60) * 1000)
      if (request !== savedRequest.current) return
      if (j.status === 'failed' || !j.result) {
        const err = j.error
        throw toApiError({ response: { data: { error: err ?? undefined }, status: 502 } }, 'MSG-04')
      }
      const detail = await api.detail(docId, (j.mode ?? summaryMode) as SummaryMode)
      if (request !== savedRequest.current) return
      setResult(detail)
      setResultTab('summary')
      setJob({ stage: 'done', docId })
      setToast(MSG['MSG-08'])
      setTimeout(() => setToast(null), 2500)
    } catch (e) {
      if (request !== savedRequest.current) return
      setJob({ stage: 'error', docId, error: toApiError(e, 'MSG-04') })
    }
  }

  const loadConfig = useCallback(() => {
    api.config().then((c) => { setCfg(c); setCfgError(null) }).catch((e) => setCfgError(toApiError(e).message))
  }, [])
  useEffect(loadConfig, [loadConfig])

  // SCR-05 문서 목록 검색: 목록 탭에 처음 들어가면 최신순 10건
  const searchList = useCallback(async (m: SearchMode, query: string, p: number) => {
    setListLoading(true); setListError(null); setListNote(null)
    try {
      if (m === 'keyword') {
        const r = await api.list(query.trim(), p)
        setListRows(r.items); setListTotal(r.total); setListSize(r.page_size); setListPage(r.page)
      } else {
        const r = await api.similar(query.trim())
        setListRows(r.items); setListTotal(r.items.length); setListPage(1)
        // 요약된 문서 중 색인에서 빠진 게 있으면 알린다 (v0.26 — 예전엔 0건일 때만 안내해 일부 누락을 알 수 없었음)
        const coverage = similarCoverageNote(r.summarized_documents ?? 0, r.indexed_documents, r.failed_documents ?? 0)
        if (coverage) setListNote(coverage)
        else if (!r.indexed_documents) setListNote('아직 유사 검색용 색인이 만들어진 문서가 없습니다. (요약을 마친 문서가 색인됩니다)')
      }
    } catch (e) {
      setListError(toApiError(e).message); setListRows([])
    } finally {
      setListLoading(false)
    }
  }, [])
  useEffect(() => {
    if (tab === 'list' && listRows === null && !listLoading) void searchList('keyword', '', 1)
  }, [tab, listRows, listLoading, searchList])
  const listPages = Math.max(1, Math.ceil(listTotal / listSize))

  const busy = job.stage === 'uploading' || job.stage === 'extracting' || job.stage === 'summarizing'
  const allowed = cfg?.allowed_exts ?? DEFAULT_EXTS
  const maxMb = cfg?.max_upload_mb ?? 20
  const timeoutS = cfg?.ai_timeout_s ?? 600

  const chooseFile = (f: File) => {
    if (location.pathname !== '/') {
      handledUrl.current = '/'
      void navigate('/')
    }
    // 고르는 즉시 형식·크기 검사 (MSG-01/02). HWP 는 서버에 변환기가 없으면 미리 막는다
    const err = checkFile(f, allowed, maxMb)
      ?? (isHwp(f) && cfg?.hwp?.available === false ? HWP_UNAVAILABLE : null)
      ?? (isOffice(f) && cfg?.office?.available === false ? OFFICE_UNAVAILABLE : null)
    clearBlockLink()
    savedRequest.current += 1
    setModeLoading(false)
    setPreviewRequest({ status: 'idle' })
    setFileError(err)
    setFile(err ? null : f)
    setConverted(null)
    setResult(null)
    setJob({ stage: 'idle' })
    setResultTab('summary')
  }

  /** 시작하기 / 다시 시도. summaryOnly: 업로드가 이미 끝났으면 IF-02 만 다시 */
  const run = async (summaryOnly: boolean) => {
    if (job.stage === 'loading') return
    let docId = summaryOnly ? job.docId : undefined
    // 같은 파일이 이미 서버에서 돌고 있으면 중복 시작하지 않고 그쪽으로 붙는다 (1시간 이내 것만)
    if (!summaryOnly && file) {
      const dupe = liveJobs.find((j) => isPillJob(j) && j.file_name === file.name
        && Date.now() / 1000 - j.created_at < 3600)
      if (dupe) {
        setToast(MSG['MSG-09'])
        setTimeout(() => setToast(null), 2500)
        openJob(dupe)
        return
      }
    }
    if (summaryOnly && docId != null) {
      const live = findActiveJob(liveJobs, docId, summaryMode)
      if (live) {
        setToast(MSG['MSG-09'])
        setTimeout(() => setToast(null), 2500)
        void followJob(live)
        return
      }
    }
    const startedAt = Date.now()
    const request = ++savedRequest.current   // 다른 문서로 이동하면 이 실행의 늦은 응답을 버린다
    clearBlockLink()                                       // 같은 문서를 다시 요약해도 예전 블록 강조·이동이 남지 않게
    try {
      if (docId === undefined) {
        if (!file) return
        const srcFile = file   // 화면 파일이 바뀌어도 이 실행은 처음 고른 파일로 간다
        setJob({ stage: 'uploading', uploadPct: 0, startedAt })
        const up = await api.upload(srcFile, {
          timeoutMs: (timeoutS * Math.max(1, preview.pages) + 60) * 1000,
          // 이 실행이 아직 화면 주인일 때만 진행을 그린다 — 처리 중에 다른 파일을 올리면(대기열) 예전 업로드의
          // 진행(예: 쪽 8/10)이 새 파일 화면에 섞여 들어가던 것 방지
          onProgress: (pct) => { if (request === savedRequest.current) setJob((j) => (j.stage === 'uploading' ? { ...j, uploadPct: pct } : j)) },
          onUploaded: () => { if (request === savedRequest.current) setJob((j) => (j.stage === 'uploading' ? { ...j, stage: 'extracting' } : j)) },
          onExtractProgress: (p) => {
            if (request === savedRequest.current) {
              setJob((j) => (j.stage === 'uploading' || j.stage === 'extracting' ? { ...j, stage: 'extracting', progress: p } : j))
            }
          },
        })
        docId = up.document_id
        if (isHwp(srcFile) || isOffice(srcFile)) {           // 변환 PDF 로 미리보기 교체 (실패해도 요약은 계속)
          const reqSnap = request
          api.original(up.document_id, pdfName(srcFile.name)).then(
            (original) => {
              // 늦게 도착한 예전 문서의 변환본이 지금 화면을 덮지 않게 (다른 파일 열기·새 실행은 request 를 올린다)
              if (reqSnap !== savedRequest.current) return
              setConverted(original)
            },
            () => undefined)
        }
      }
      const id = docId
      // 작업 큐에 등록 후 완료까지 대기 (WS 실시간). 동시 요청은 서버에서 순차 처리.
      const created = await api.createJob(id, { mode: summaryMode })
      // 이미 다른 화면으로 이동했으면 UI 를 덮지 않는다 (작업은 서버에서 계속 돌고, 알약·완료 토스트로만 알림)
      if (request !== savedRequest.current) return
      setJob({ stage: 'summarizing', docId: id, jobId: created.job_id, uploadPct: 100, startedAt })
      const finished = await waitForJob(created.job_id, (timeoutS * (summaryMode === 'sections' ? 10 : 3) + 60) * 1000)
      if (request !== savedRequest.current) return
      if (finished.status === 'failed' || !finished.result) {
        throw toApiError({ response: { data: { error: finished.error ?? undefined }, status: 502 } }, 'MSG-04')
      }
      const detail = await api.detail(id, summaryMode)
      if (request !== savedRequest.current) return
      if (window.location.pathname !== '/documents') showDocumentUrl(id, summaryMode, true)
      setResult(detail)
      setResultTab('summary')
      setJob({ stage: 'done', docId: id })
      setToast(MSG['MSG-08'])
      setTimeout(() => setToast(null), 2500)
    } catch (e) {
      if (request !== savedRequest.current) return
      setJob({ stage: 'error', docId, error: toApiError(e, docId === undefined ? 'MSG-03' : 'MSG-04') })
    }
  }

  /** 제목 클릭 → 홈(요약하기 첫 화면). 처리 중이어도 첫 화면으로 — 진행 중인 작업은 서버 대기열에서 계속되고
   *  헤더 알약·완료 알림으로 보인다 (화면만 떠남: run 은 request 가 바뀌어 이후 화면을 건드리지 않음) */
  const goHome = () => {
    void navigate('/')
    reset()
  }

  const reset = () => {
    savedRequest.current += 1
    setModeLoading(false)
    setPreviewRequest({ status: 'idle' })
    clearBlockLink()
    setFile(null); setConverted(null); setFileError(null); setResult(null); setJob({ stage: 'idle' }); setResultTab('summary')
  }

  /** 문서 목록에서 열기: 진행중 작업이면 그 UI를 이어보고, 아니면 저장된 결과를 불러온다. */
  const openSaved = (id: number, _name: string, mode?: SummaryMode | null) => {
    void navigate(documentUrl(id, mode))
  }

  const loadSaved = async (id: number, mode?: SummaryMode | null) => {
    // (예전엔 '같은 이름의 파일을 올리는 중' 이면 저장된 결과 대신 진행 화면을 보였다 — 이름만 같은 예전 문서도 납치돼서 제거.
    //  올리는 중인 새 문서는 아직 문서 번호가 없어 목록에서는 작업 행(onOpenJob)으로만 열린다)
    // 소켓에 잡힌 진행중 작업이 있으면 즉시 이어보기. 저장된 결과 행(mode 있음)을 눌렀는데
    // 그 방식의 진행중 작업이 없으면 저장된 결과를 보여준다 (다른 방식 진행중으로 납치 금지)
    const live = findActiveJob(liveJobs, id, mode)
    if (live && (mode == null || live.mode === mode)) { void followJob(live); return }
    const request = ++savedRequest.current
    setModeLoading(false)
    // 소켓에 아직 안 뜬 경합 대비: 서버에 한 번 확인
    try {
      const active = await api.activeJob(id)
      if (request !== savedRequest.current) return
      if (active && (mode == null || active.mode === mode)) { void followJob(active); return }
    } catch { /* 조회 실패는 저장 결과 경로로 계속 */ }
    if (request !== savedRequest.current) return
    setJob({ stage: 'loading' })
    setFile(null)
    setConverted(null)
    setResult(null)
    setPreviewRequest({ status: 'loading' })
    clearBlockLink()
    setFileError(null)
    try {
      const detail = await api.detail(id, mode)
      if (request !== savedRequest.current) return
      showDocumentUrl(id, detail.summary?.mode ?? mode ?? 'default', true)
      setResult(detail.summary ? detail : null)
      if (detail.summary) setSummaryMode(detail.summary.mode ?? 'default')    // 저장된 결과의 요약 방식으로 맞춤
      setJob(detail.summary ? { stage: 'done', docId: id } : { stage: 'idle', docId: id })
      setResultTab('summary')
      // 원본 미리보기 (HWP·Office 는 백엔드가 변환 PDF 를 준다). 실패해도 결과는 보임
      setConverted(null)
      const name = detail.file_name
      const office = isHwp({ name }) || isOffice({ name })
      try {
        const original = await api.original(id, office ? pdfName(name) : name)
        if (request !== savedRequest.current) return
        // 변환 PDF 를 converted 로도 둬야 블록 오버레이 조건(previewFile === converted)이 맞는다
        if (office) setConverted(original)
        setFile(original)
        setPreviewRequest({ status: 'idle' })
      } catch (e) {
        if (request !== savedRequest.current) return
        const error = toApiError(e)
        setPreviewRequest({ status: 'error', message: error.code === 'HTTP_404' || error.code === 'NOT_FOUND'
          ? '원본 파일을 찾을 수 없습니다' : '원본 파일을 불러오지 못했습니다. 잠시 후 다시 열어 주세요.' })
      }
    } catch (e) {
      if (request !== savedRequest.current) return
      setPreviewRequest({ status: 'idle' })
      setJob({ stage: 'error', error: toApiError(e) })
    }
  }

  /** 요약 방식 선택. 결과 화면에서 이 문서에 이미 저장된 방식으로 바꾸면 그 결과를 바로 보여 준다 (다시 요약하지 않음) */
  const chooseSummaryMode = async (m: SummaryMode) => {
    setSummaryMode(m)
    if (job.stage !== 'done' || !result || result.summary?.mode === m || !result.modes?.includes(m)) return
    const request = ++savedRequest.current
    const id = result.document_id
    setModeLoading(true)
    try {
      const detail = await api.detail(id, m)
      if (request !== savedRequest.current) return
      clearBlockLink()
      setResult(detail)
      showDocumentUrl(id, m)
    } catch (e) {
      if (request !== savedRequest.current) return
      setToast(toApiError(e).message)
      setTimeout(() => setToast(null), 2500)
    } finally {
      if (request === savedRequest.current) setModeLoading(false)
    }
  }

  /** 목록에서 결과를 지웠을 때: 지금 열린 결과(또는 문서 전체)였으면 첫 화면으로, 다른 방식만 지웠으면 저장 목록만 갱신 */
  const onDeleted = (id: number, mode: SummaryMode | null, documentDeleted: boolean) => {
    const shownId = result?.document_id ?? ('docId' in job ? job.docId : undefined)
    if (shownId !== id) return
    if (documentDeleted || !result || result.summary?.mode === mode) reset()
    else setResult({ ...result, modes: (result.modes ?? []).filter((x) => x !== mode) })
  }

  /** 목록에서 결과 삭제 (v0.22): 마지막 결과면 업로드 파일까지 */
  const removeListRow = async (r: ListRow) => {
    const mode = r.mode ?? null
    if (!window.confirm(deleteConfirm(r.file_name, mode, shortTime(r.created_at), r.doc_modes ?? []))) return
    const key = listRowKey(r)
    setDeletingKey(key); setListError(null)
    try {
      const res = await api.remove(r.document_id, mode)
      onDeleted(r.document_id, mode, res.document_deleted)
      // 지금 쪽이 비면 앞 쪽으로 (행 1개 남은 상태에서 지운 경우)
      const lastOnPage = (listRows?.length ?? 0) <= 1 && listPage > 1
      await searchList('keyword', listQ, lastOnPage ? listPage - 1 : listPage)
      setListNote(res.document_deleted ? `'${r.file_name}' 을(를) 삭제했습니다 (업로드 파일 포함).`
        : `'${r.file_name}' 의 ${MODE_LABEL[mode!]} 요약 결과를 삭제했습니다.`)
    } catch (e) {
      setListError(toApiError(e).message)
    } finally {
      setDeletingKey(null)
    }
  }

  /** 목록에서 다시 색인 (v0.26): 실패하면 이유를 안내 */
  const reindexListRow = async (r: ListRow) => {
    setReindexingId(r.document_id); setListError(null)
    try {
      const res = await api.reindex(r.document_id)
      await searchList('keyword', listQ, listPage)
      setListNote(res.failed.length ? `'${r.file_name}' 다시 색인 실패: ${res.failed[0].error}`
        : `'${r.file_name}' 을(를) 다시 색인했습니다. 이제 유사 문서 검색에 나옵니다.`)
    } catch (e) {
      setListError(toApiError(e).message)
    } finally {
      setReindexingId(null)
    }
  }

  const previewFile = converted ?? file
  // PDF 는 미리보기에서 쪽수를 알 수 있으므로 상한을 넘으면 올리기 전에 알린다 (HWP 는 변환 후 서버가 알림)
  const maxPages = cfg?.max_pages ?? 300
  const pageLimitError = file && !converted && preview.pages > maxPages
    ? `문서가 너무 깁니다 (${preview.pages}쪽). ${maxPages}쪽 이하 문서만 처리할 수 있습니다.` : null
  const shownFileError = fileError ?? pageLimitError
  const extractKind: ExtractKind = file && isHwp(file) ? 'hwp' : file && isOffice(file) ? 'office' : preview.needsOcr ? 'ocr' : 'text'

  // 결과가 나온 뒤에도 요약 방식을 바꾸면 같은 문서를 그 방식으로 다시 요약할 수 있다 (업로드 없이 IF-02 만)
  const doneMode = result?.summary?.mode ?? 'default'
  const modeChanged = job.stage === 'done' && summaryMode !== doneMode
  const linkedDoc = job.stage === 'done' ? result : null
  const savedLoading = job.stage === 'loading'
  const docId = 'docId' in job ? job.docId : undefined
  const canSubmit = !modeLoading && !savedLoading && !busy && (!!file || docId !== undefined) && !shownFileError && (job.stage !== 'done' || modeChanged)
  // 진입점 정리: 시작 전(파일만 고른 상태 포함)에는 미리보기·결과 칸을 숨긴다.
  // 처리 중·불러오기·오류·저장 문서·결과가 있을 때만 보여준다.
  const showWorkspace = !!result || busy || job.stage === 'loading' || job.stage === 'error'
    || (job.stage === 'idle' && job.docId !== undefined)
  // 내가 보지 않는 사이 끝난 작업: 토스트로 알린다 (목록 새로고침은 아래 스냅샷 감시기가 담당)
  const [mountTime] = useState(() => Date.now() / 1000)
  const seenFinished = useRef<Set<string>>(new Set())
  useEffect(() => {
    for (const j of liveJobs) {
      if ((j.status === 'done' || j.status === 'failed') && !seenFinished.current.has(j.job_id)) {
        seenFinished.current.add(j.job_id)
        if (seenFinished.current.size > 200) seenFinished.current.clear()
        if ((j.created_at ?? 0) < mountTime - 5) continue   // 이전 세션(새로고침 전) 작업은 알리지 않음
        const viewing = (job.stage === 'done' && result?.document_id === j.document_id)
          || (job.stage === 'error' && job.docId === j.document_id)
        if (viewing) continue
        if (j.status === 'done') {
          setToast(`'${j.file_name}' 요약이 끝났습니다`)
          setTimeout(() => setToast(null), 2500)
        } else {
          setToast(j.error?.message || MSG['MSG-04'])
          setTimeout(() => setToast(null), 3000)
        }
      }
    }
  }, [liveJobs, job, result, tab, mountTime])
  // 문서 목록 자동 새로고침: 새 작업·상태 변경·문서 연결이 보이면 목록을 다시 읽는다 (쿨다운 5초, 목록 탭에서만)
  const jobsSig = useRef(new Map<string, string>())
  const snapInit = useRef(false)
  const listStale = useRef(false)
  const lastListRefresh = useRef(0)
  const prevTab = useRef(tab)
  useEffect(() => {
    const changed = jobsSnapshotDiff(jobsSig.current, liveJobs)
    if (!snapInit.current) {   // 첫 스냅샷은 기록만 (목록 탭 자체 로딩과 중복 호출 방지)
      snapInit.current = true
      if (changed && tab !== 'list') listStale.current = true
      return
    }
    if (changed && tab !== 'list') listStale.current = true
    if (tab !== 'list' || listLoading) return
    const due = changed || listStale.current
    if (!due || Date.now() - lastListRefresh.current < 5000) return
    listStale.current = false
    lastListRefresh.current = Date.now()
    void searchList(listMode, listQ, listPage)
  }, [liveJobs, tab, listLoading, listMode, listQ, listPage, searchList])
  // 목록 탭으로 들어오면 쌓인 변경을 쿨다운 없이 1회 즉시 반영
  useEffect(() => {
    const entered = prevTab.current !== 'list' && tab === 'list'
    prevTab.current = tab
    if (!entered || listStale.current === false || listLoading) return
    listStale.current = false
    lastListRefresh.current = Date.now()
    void searchList(listMode, listQ, listPage)
  }, [tab, listLoading, listMode, listQ, listPage, searchList])
  // 따라가는 작업의 실시간 진행 (WS 받으면 즉시, 안 오면 2초 폴링이 메꿈)
  const followedJob = job.stage === 'summarizing' && job.jobId
    ? liveJobs.find((j) => j.job_id === job.jobId) : undefined
  const followedProgress = followedJob?.progress
  // 차례를 못 받은 요약 작업(queued/waiting)은 작업공간에 '대기 중…'으로 보여준다
  const followedWaiting = job.stage === 'summarizing' && followedJob != null
    && (followedJob.status === 'queued' || followedJob.status === 'waiting')
  const followedQueueIdx = followedJob ? waitIndex(liveJobs, followedJob) : -1
  const queueNote = followedQueueIdx > 0 ? ` (대기 ${followedQueueIdx + 1}번째)` : ''
  // 따라가는 작업의 요약 단계(조각 메모·구간·최종)와 생성 중인 최종 요약 글 — main 의 ?stream=1 진행과 같은 형식 (D24)
  const summaryProgress: ExtractProgress | undefined = job.stage === 'summarizing' && followedProgress
    && typeof followedProgress.step === 'string'
    ? { step: followedProgress.step, page: followedProgress.page ?? 0, pages: followedProgress.pages ?? 0 } : undefined
  const tailDraft = useJobDraft(job.stage === 'summarizing' ? job.jobId : undefined, (timeoutS * 10 + 60) * 1000)
  const summaryDraft = job.stage === 'summarizing' ? (tailDraft || followedProgress?.draft) : undefined
  // 단계 문구 뒤에 구간 제목 (예: '구간별로 요약 중… 구간 2/5 · 시스템 구성')
  const jobNote = job.stage === 'summarizing' && followedProgress?.title ? ` · ${followedProgress.title}` : ''
  // 알약은 서버 확정 작업만 (업로드·추출·대기·실행). 프론트에서 지어내지 않는다.
  const liveActive = liveJobs.filter(isPillJob)
  const pillJobs = liveActive.slice(0, 8)
  /** 서버 업로드 작업 따라가기: 문서 연결될 때까지 서버 진행률을 보여주고, 열리면 연다.
   *  이 탭에서 올린 게 아니라 파일이 없어도 된다 — 전부 WS·HTTP 확정값으로만 그린다. */
  const followUploading = async (target: JobInfo) => {
    const request = ++savedRequest.current
    setTab('upload')
    clearBlockLink()
    setModeLoading(false)
    setFileError(null)
    setResult(null)
    setResultTab('summary')
    setPreviewRequest({ status: 'idle' })
    setFile(null)
    setConverted(null)
    const t0 = Date.now()
    setJob({ stage: 'extracting', uploadPct: 100, startedAt: t0 })
    try {
      const linked = await waitForJobLink(target.job_id, (timeoutS * 10 + 60) * 1000, (cur) => {
        if (request !== savedRequest.current || !cur.progress) return
        const p = cur.progress
        setJob((jj) => (jj.stage === 'extracting'
          ? { ...jj, progress: { page: p.page ?? 0, pages: p.pages ?? 0, step: p.step ?? 'extracting' } } : jj))
      })
      if (request !== savedRequest.current) return
      if (linked.document_id == null) return
      openSaved(linked.document_id, linked.file_name, null)
    } catch (e) {
      if (request !== savedRequest.current) return
      setJob({ stage: 'error', error: toApiError(e, 'MSG-04') })
    }
  }
  /** 알약에서 고른 그 작업을 그대로 따라간다 (같은 문서의 다른 방식과 섞지 않음).
   *  문서 미연결(업로드·추출중)이면 서버 진행률을 따라가다 연결되면 그 문서를 연다. */
  const openJob = (j: JobInfo | null) => {
    if (!j) { setTab('upload'); return }
    if (j.document_id == null) {
      if (j.status === 'uploading' || j.status === 'extracting' || j.status === 'waiting') { void followUploading(j); return }
      setTab('upload')
      return
    }
    if (isFollowableJob(j)) { void followJob(j); return }
    void openSaved(j.document_id, j.file_name, j.mode ?? null)
  }
  const blockedReason = savedLoading || modeLoading ? '문서를 불러오는 중입니다' : busy ? '처리 중입니다'
    : job.stage === 'done' && !modeChanged ? "이미 이 방식으로 요약했습니다. 요약 방식을 바꾸거나 '새 문서 요약'으로 새로 시작하세요"
    : !file && docId === undefined ? '파일을 먼저 선택하세요' : shownFileError ? '선택한 파일을 사용할 수 없습니다' : null

  const applyRoute = useEffectEvent(() => {
    const url = location.pathname + location.search
    if (handledUrl.current === url) { handledUrl.current = null; return }
    handledUrl.current = null
    if (route.kind === 'detail') {
      void loadSaved(route.id, route.mode)
    } else if (route.kind === 'home') {
      reset()
    } else if (route.kind === 'list' || route.kind === 'missing') {
      savedRequest.current += 1
    }
  })
  useEffect(() => { applyRoute() }, [location.pathname, location.search])

  return {
    route, extractKind, summaryProgress, allowed, blockNavigation, blockedReason,
    busy, canSubmit, cfg, cfgError, chooseFile, chooseSummaryMode,
    converted, deletingKey, docId, file, fileError, followedWaiting,
    goHome, hoveredBlock, job, jobNote, jobsConnected, linkedDoc,
    listError, listLoading, listMode, listNote, listPage, listPages,
    listQ, listRows, listTotal, liveByDoc, liveJobs, loadConfig,
    maxMb, openJob, openSaved, pillJobs, preview, previewFile,
    previewRequest, queueNote, reindexListRow, reindexingId, removeListRow, result,
    resultTab, run, savedLoading, searchList, setBlockNavigation, setHoveredBlock,
    setListMode, setListQ, setPreview, setResultTab, showWorkspace, shownFileError,
    shownTotal, summaryDraft, summaryMode, tab, toast, totalActive,
  }
}
