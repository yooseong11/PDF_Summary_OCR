import { useState, type Dispatch, type SetStateAction, type RefObject } from 'react'
import { api } from '../api/client'
import type { ClientConfig } from '../api/types'
import type { Job } from './useAppController'
import { DEFAULT_EXTS, checkFile, isHwp, isOffice, pdfName } from '../lib/files'
import { HWP_UNAVAILABLE, OFFICE_UNAVAILABLE } from '../messages'

interface Options {
  cfg: ClientConfig | null
  requestRef: RefObject<number>
  setJob: Dispatch<SetStateAction<Job>>
  onChoose: () => void
}

/** AppProvider에서 호출하여 페이지 이동에도 전송과 파일 상태의 수명을 유지한다. */
export function useUpload({ cfg, requestRef, setJob, onChoose }: Options) {
  const [file, setFile] = useState<File | null>(null)
  const [fileError, setFileError] = useState<string | null>(null)
  const [preview, setPreview] = useState({ pages: 1, needsOcr: false })
  const [converted, setConverted] = useState<File | null>(null)   // HWP 를 변환한 PDF (업로드 후 미리보기용)
  const allowed = cfg?.allowed_exts ?? DEFAULT_EXTS
  const maxMb = cfg?.max_upload_mb ?? 20
  const timeoutS = cfg?.ai_timeout_s ?? 600

  const chooseFile = (f: File) => {
    // 고르는 즉시 형식·크기 검사 (MSG-01/02). HWP 는 서버에 변환기가 없으면 미리 막는다
    const err = checkFile(f, allowed, maxMb)
      ?? (isHwp(f) && cfg?.hwp?.available === false ? HWP_UNAVAILABLE : null)
      ?? (isOffice(f) && cfg?.office?.available === false ? OFFICE_UNAVAILABLE : null)
    requestRef.current += 1
    setFileError(err)
    setFile(err ? null : f)
    setConverted(null)
    onChoose()
  }

  const uploadFile = async (srcFile: File, request: number, startedAt: number) => {
    setJob({ stage: 'uploading', uploadPct: 0, startedAt })
    const up = await api.upload(srcFile, {
      timeoutMs: (timeoutS * Math.max(1, preview.pages) + 60) * 1000,
      // 이 실행이 아직 화면 주인일 때만 진행을 그린다 — 처리 중에 다른 파일을 올리면(대기열) 예전 업로드의
      // 진행(예: 쪽 8/10)이 새 파일 화면에 섞여 들어가던 것 방지
      onProgress: (pct) => { if (request === requestRef.current) setJob((j) => (j.stage === 'uploading' ? { ...j, uploadPct: pct } : j)) },
      onUploaded: () => { if (request === requestRef.current) setJob((j) => (j.stage === 'uploading' ? { ...j, stage: 'extracting' } : j)) },
      onExtractProgress: (p) => {
        if (request === requestRef.current) {
          setJob((j) => (j.stage === 'uploading' || j.stage === 'extracting' ? { ...j, stage: 'extracting', progress: p } : j))
        }
      },
    })
    if (isHwp(srcFile) || isOffice(srcFile)) {           // 변환 PDF 로 미리보기 교체 (실패해도 요약은 계속)
      const reqSnap = request
      api.original(up.document_id, pdfName(srcFile.name)).then(
        (original) => {
          // 늦게 도착한 예전 문서의 변환본이 지금 화면을 덮지 않게 (다른 파일 열기·새 실행은 request 를 올린다)
          if (reqSnap !== requestRef.current) return
          setConverted(original)
        },
        () => undefined)
    }
    return up.document_id
  }

  return { file, setFile, fileError, setFileError, converted, setConverted,
    preview, setPreview, allowed, maxMb, chooseFile, uploadFile }
}
