// Axios 공통 인스턴스 + API 함수. 오류 응답은 여기 한 곳에서 화면 메시지(MSG)로 바꾼다 (화면 정의서 4장).
import axios, { AxiosError } from 'axios'
import { MSG, type MsgId } from '../messages'
import type {
  ProcessingProgress, ClientConfig, DocumentDetail, ListResponse, LlmChoice, SimilarResponse, SummaryResponse, UploadResponse,
} from './types'

export const http = axios.create({ baseURL: '/api' })

/** 사용자에게 보여줄 오류. msgId 가 있으면 MSG 정의 문구를 쓴다. */
export class ApiError extends Error {
  msgId: MsgId | null
  code: string
  detail: string
  constructor(message: string, msgId: MsgId | null, code: string, detail = '') {
    super(message)
    this.msgId = msgId
    this.code = code
    this.detail = detail
  }
}

interface ErrorBody { error?: { code?: string; msg_id?: string | null; message?: string; detail?: string } }

export function toApiError(err: unknown, fallback: MsgId = 'MSG-04'): ApiError {
  if (err instanceof ApiError) return err
  if (axios.isCancel(err)) return new ApiError(MSG['MSG-04'], 'MSG-04', 'CANCELED')
  const ax = err as AxiosError<ErrorBody>
  if (ax.code === 'ECONNABORTED' || ax.code === 'ETIMEDOUT') {
    return new ApiError(MSG['MSG-04'], 'MSG-04', 'TIMEOUT', '제한 시간 초과')
  }
  // 응답이 없거나, 개발 서버 프록시가 백엔드에 연결하지 못한 경우 → 서버 연결 실패
  if (!ax.response || (ax.response.status >= 502 && ax.response.status <= 504 && !ax.response.data?.error)) {
    return new ApiError(MSG['MSG-05'], 'MSG-05', 'NETWORK')
  }
  const e = ax.response.data?.error
  const msgId = (e?.msg_id ?? null) as MsgId | null
  const message = msgId && msgId !== 'MSG-02' ? MSG[msgId] : e?.message ?? MSG[fallback]
  return new ApiError(message, msgId, e?.code ?? `HTTP_${ax.response.status}`, e?.detail ?? '')
}

async function call<T>(p: Promise<{ data: T }>, fallback?: MsgId): Promise<T> {
  try {
    return (await p).data
  } catch (err) {
    throw toApiError(err, fallback)
  }
}

export const api = {
  progress: (jobId: string, signal: AbortSignal) => call<ProcessingProgress>(http.get(`/documents/progress/${jobId}`, { signal, timeout: 5000 })),
  config: () => call<ClientConfig>(http.get('/config')),

  /** IF-01 업로드 및 텍스트·OCR 추출 */
  upload: (file: File, opts: { jobId?: string; onProgress?: (pct: number) => void; onUploaded?: () => void; timeoutMs?: number; signal?: AbortSignal }) => {
    const form = new FormData()
    form.append('file', file)
    return call<UploadResponse>(http.post('/documents', form, {
      params: { job_id: opts.jobId },
      timeout: opts.timeoutMs,
      signal: opts.signal,
      onUploadProgress: (e) => {
        const pct = e.total ? Math.round((e.loaded / e.total) * 100) : 0
        opts.onProgress?.(pct)
        if (e.total && e.loaded >= e.total) opts.onUploaded?.()
      },
    }), 'MSG-03')
  },

  /** IF-02 키워드 분류 및 요약 */
  summarize: (id: number, llm: LlmChoice, opts: { jobId?: string; timeoutMs?: number; signal?: AbortSignal } = {}) =>
    call<SummaryResponse>(http.post(`/documents/${id}/summary`, { llm }, { params: { job_id: opts.jobId }, timeout: opts.timeoutMs, signal: opts.signal })),

  /** IF-03 문서 목록·검색 */
  list: (q: string, page: number) => call<ListResponse>(http.get('/documents', { params: { q: q || undefined, page } })),

  /** IF-04 문서 상세 */
  detail: (id: number) => call<DocumentDetail>(http.get(`/documents/${id}`)),

  /** 저장된 원본 파일 (미리보기용) */
  original: async (id: number, name: string): Promise<File> => {
    const blob = await call<Blob>(http.get(`/documents/${id}/file`, { responseType: 'blob' }))
    return new File([blob], name, { type: blob.type })
  },

  /** IF-05 요약 파일 다운로드 → 브라우저 저장 */
  download: async (id: number, format: 'txt' | 'pdf', fileName: string) => {
    const blob = await call<Blob>(http.get(`/documents/${id}/download`, { params: { format }, responseType: 'blob' }))
    const stem = fileName.replace(/\.[^.]+$/, '')
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `${stem}_summary.${format}`
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 1000)
  },

  /** IF-06 유사 문서 검색 */
  similar: (q: string) => call<SimilarResponse>(http.get('/search/similar', { params: { q } })),
}
