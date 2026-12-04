// Axios 공통 인스턴스 + API 함수. 오류 응답은 여기 한 곳에서 화면 메시지(MSG)로 바꾼다 (화면 정의서 4장).
import axios, { AxiosError, type AxiosRequestConfig } from 'axios'
import { newStreamState, pushText, type ExtractProgress } from '../lib/progress'
import { MSG, type MsgId } from '../messages'
import type {
  AskResponse, AskTurn, ClientConfig, DeleteResponse, DocumentDetail, JobInfo, JobListResponse, ListResponse, ReindexResponse, SimilarResponse,
  SummaryMode, SummaryResponse, UploadResponse,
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
  // 스트리밍 업로드는 응답을 문자열로 받으므로 오류 본문도 먼저 JSON 으로 읽는다
  let data = ax.response?.data as ErrorBody | string | undefined
  if (typeof data === 'string') {
    try { data = JSON.parse(data) as ErrorBody } catch { data = undefined }
  }
  // 응답이 없거나, 개발 서버 프록시가 백엔드에 연결하지 못한 경우 → 서버 연결 실패
  if (!ax.response || (ax.response.status >= 502 && ax.response.status <= 504 && !data?.error)) {
    return new ApiError(MSG['MSG-05'], 'MSG-05', 'NETWORK')
  }
  const e = data?.error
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

/** ?stream=1 NDJSON 응답: 누적 응답 텍스트에서 완성된 줄만 꺼내 진행을 알리고, 마지막 줄({done})에서 결과·오류를 꺼낸다 */
async function postStream<T>(url: string, data: unknown, config: AxiosRequestConfig,
                             onProgress: ((p: ExtractProgress) => void) | undefined, fallback: MsgId): Promise<T> {
  const st = newStreamState()
  let final: { result?: T; error?: ErrorBody['error'] } = {}
  const feed = (fullText: string) => {
    for (const ev of pushText(st, fullText)) {
      if (ev.done === true) final = ev as typeof final
      else if (typeof ev.page === 'number' && typeof ev.step === 'string') onProgress?.(ev as unknown as ExtractProgress)
    }
  }
  try {
    const res = await http.post(url, data, {
      ...config, responseType: 'text',
      onDownloadProgress: (e) => {
        const xhr = (e.event?.target ?? null) as { responseText?: string } | null
        if (xhr && typeof xhr.responseText === 'string') feed(xhr.responseText)
      },
    })
    feed(typeof res.data === 'string' ? res.data : '')
    if (final.error) throw toApiError({ response: { data: { error: final.error }, status: 422 } }, fallback)
    if (!final.result) throw toApiError({ code: 'ECONNABORTED' }, fallback)   // 결과 없이 끊긴 스트림은 시간 초과로 안내
    return final.result
  } catch (err) {
    throw toApiError(err, fallback)
  }
}

export const api = {
  config: () => call<ClientConfig>(http.get('/config')),

  /** IF-01 업로드 및 텍스트·OCR 추출. onExtractProgress 를 주면 ?stream=1 로 받아 쪽·단계 진행을 알린다 (NDJSON) */
  upload: (file: File, opts: { onProgress?: (pct: number) => void; onUploaded?: () => void; timeoutMs?: number; signal?: AbortSignal;
                              onExtractProgress?: (p: ExtractProgress) => void }) => {
    const form = new FormData()
    form.append('file', file)
    // 그림 속 글자 읽기는 서버 기본값(켬)을 따른다 (v0.16 화면 선택 제거)
    const onUploadProgress = (e: { loaded: number; total?: number }) => {
      const pct = e.total ? Math.round((e.loaded / e.total) * 100) : 0
      opts.onProgress?.(pct)
      if (e.total && e.loaded >= e.total) opts.onUploaded?.()
    }
    if (!opts.onExtractProgress) {
      return call<UploadResponse>(http.post('/documents', form, { timeout: opts.timeoutMs, signal: opts.signal, onUploadProgress }), 'MSG-03')
    }
    return postStream<UploadResponse>('/documents?stream=1', form,
      { timeout: opts.timeoutMs, signal: opts.signal, onUploadProgress }, opts.onExtractProgress, 'MSG-03')
  },

  /** IF-02 키워드 분류 및 요약 (로컬 모델). mode: 'sections' 이면 내용 구간별 요약도 만든다.
   *  onProgress 를 주면 ?stream=1 로 받아 조각 메모·구간·최종 요약 단계를 알린다 (NDJSON) */
  summarize: (id: number, opts: { timeoutMs?: number; signal?: AbortSignal; mode?: SummaryMode;
                                  onProgress?: (p: ExtractProgress) => void } = {}) => {
    const body = { llm: 'local', mode: opts.mode ?? 'default' }
    const config = { timeout: opts.timeoutMs, signal: opts.signal }
    if (!opts.onProgress) return call<SummaryResponse>(http.post(`/documents/${id}/summary`, body, config))
    return postStream<SummaryResponse>(`/documents/${id}/summary?stream=1`, body, config, opts.onProgress, 'MSG-04')
  },

  /** 문서 질문하기. onDelta 에 생성 중인 답변 조각이 오고, 끝나면 답변·근거 쪽을 돌려준다. signal 로 취소 */
  ask: (id: number, question: string, history: AskTurn[], opts: { signal?: AbortSignal; onDelta?: (text: string) => void } = {}) =>
    postStream<AskResponse>(`/documents/${id}/ask?stream=1`, { question, history }, { signal: opts.signal },
      (p) => { if (p.step === 'answer' && p.delta) opts.onDelta?.(p.delta) }, 'MSG-04'),

  /** 요약 작업 큐 (WCS 대기열·이어보기용). 등록 후 즉시 반환, WS/poll 로 완료를 본다 */
  createJob: (id: number, opts: { mode?: SummaryMode } = {}) =>
    call<JobInfo>(http.post('/jobs', { document_id: id, llm: 'local', mode: opts.mode ?? 'default' }), 'MSG-04'),
  /** 따라가기용 최종 요약 꼬리: since 이후 새 글자만. WS 0.5초·폴링 2초 뭉텅이를 메운다 */
  jobDraftTail: (jobId: string, since: number, opts: { timeoutMs?: number; signal?: AbortSignal } = {}) =>
    call<{ text: string; len: number; done: boolean }>(
      http.get(`/jobs/${jobId}/draft-tail`, { params: { since }, timeout: opts.timeoutMs, signal: opts.signal })),
  jobs: () => call<JobListResponse>(http.get('/jobs')),
  job: (jobId: string) => call<JobInfo>(http.get(`/jobs/${jobId}`)),
  activeJob: (docId: number) => call<JobInfo | null>(http.get(`/documents/${docId}/active-job`)),

  /** IF-03 문서 목록·검색 */
  list: (q: string, page: number) => call<ListResponse>(http.get('/documents', { params: { q: q || undefined, page } })),

  /** IF-04 문서 상세. mode 를 주면 그 방식의 요약 결과 (없거나 생략하면 가장 최근 결과) */
  detail: (id: number, mode?: SummaryMode | null) =>
    call<DocumentDetail>(http.get(`/documents/${id}`, { params: { mode: mode ?? undefined } })),

  /** 요약 결과 삭제. mode 가 없으면 문서 전체. 마지막 결과면 서버가 업로드 파일·원문까지 지운다 */
  remove: (id: number, mode?: SummaryMode | null) =>
    call<DeleteResponse>(http.delete(`/documents/${id}`, { params: { mode: mode ?? undefined } })),

  /** 저장된 원본 파일 (미리보기용) */
  original: async (id: number, name: string): Promise<File> => {
    const blob = await call<Blob>(http.get(`/documents/${id}/file`, { responseType: 'blob' }))
    return new File([blob], name, { type: blob.type })
  },

  /** IF-05 요약 파일 다운로드 → 브라우저 저장 */
  download: async (id: number, format: 'txt' | 'pdf', fileName: string, mode?: SummaryMode | null) => {
    const blob = await call<Blob>(http.get(`/documents/${id}/download`, { params: { format, mode: mode ?? undefined }, responseType: 'blob' }))
    const stem = fileName.replace(/\.[^.]+$/, '')
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `${stem}_summary.${format}`
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 1000)
  },

  /** IF-06 유사 문서 검색 */
  similar: (q: string) => call<SimilarResponse>(http.get('/search/similar', { params: { q } })),
  /** 이 문서와 비슷한 문서 (문서 상세의 "비슷한 문서"). 서버에서 원본 파일 중복을 제외한 상위 5건을 받는다 */
  similarTo: (documentId: number) =>
    call<SimilarResponse>(http.get('/search/similar', { params: { document_id: documentId, top_k: 5 } })),

  /** 유사 검색 색인 다시 만들기 (v0.26). documentId 가 없으면 색인이 없는 요약된 문서 모두 — 실패한 문서는 failed 로 */
  reindex: (documentId?: number) =>
    call<ReindexResponse>(http.post('/search/reindex', null, { params: { document_id: documentId } }), 'MSG-05'),
}
