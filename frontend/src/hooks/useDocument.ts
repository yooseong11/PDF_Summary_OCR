import type { Dispatch, SetStateAction, RefObject } from 'react'
import { api, toApiError } from '../api/client'
import type { DocumentDetail, JobInfo, SummaryMode } from '../api/types'
import type { Job } from './useAppController'
import { findActiveJob } from '../lib/jobs'
import { isHwp, isOffice, pdfName } from '../lib/files'
import type { ResultTab } from '../lib/seg'

type Setter<T> = Dispatch<SetStateAction<T>>
interface Options {
  liveJobs: JobInfo[]
  savedRequest: RefObject<number>
  followJob: (job: JobInfo) => Promise<void>
  showDocumentUrl: (id: number, mode: SummaryMode, replace?: boolean) => void
  clearBlockLink: () => void
  setModeLoading: Setter<boolean>
  setJob: Setter<Job>
  setFile: Setter<File | null>
  setConverted: Setter<File | null>
  setResult: Setter<DocumentDetail | null>
  setPreviewRequest: Setter<{ status: 'idle' | 'loading' } | { status: 'error'; message: string }>
  setFileError: Setter<string | null>
  setSummaryMode: Setter<SummaryMode>
  setResultTab: Setter<ResultTab>
}

/** 저장 문서를 조회하며 공유 작업과 같은 요청 번호로 늦은 응답을 무효화한다. */
export function useDocument(options: Options) {
  const { liveJobs, savedRequest, followJob, showDocumentUrl, clearBlockLink,
    setModeLoading, setJob, setFile, setConverted, setResult,
    setPreviewRequest, setFileError, setSummaryMode, setResultTab } = options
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

  return { loadSaved }
}
