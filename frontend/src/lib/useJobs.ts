// 요약 작업 실시간 상태. 폴링(2초)이 뼈대, WS는 가속 (서버가 상태가 바뀔 때 밀어 준다).
// 이유: WS가 안 붙는 환경(프록시·브라우저)에서는 완료 대기가 영원히 풀리지 않는다.
// 폴링은 같은 서버 확정값을 주므로 기능이 멈추지 않고, WS가 되면 즉시 반영된다.
import { useSyncExternalStore } from 'react'
import { ApiError, api, toApiError } from '../api/client'
import { MSG } from '../messages'
import type { JobInfo, JobListResponse } from '../api/types'

export interface JobsSnapshot { jobs: JobInfo[]; totalActive: number; connected: boolean }

/** WS 주소. 기본은 화면과 같은 출처(/api/ws/jobs) — Vite 프록시(ws: true)가 백엔드로 전달하므로 백엔드 포트와 무관하다.
 *  프록시를 거치지 않고 직접 붙여야 하면 VITE_WS_URL 로 덮어쓴다 (예: ws://127.0.0.1:8000/api/ws/jobs). */
export function wsUrl(): string | null {
  try {
    const override = import.meta.env.VITE_WS_URL as string | undefined
    if (override) return override
    if (typeof location === 'undefined') return null
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:'
    return `${proto}//${location.host}/api/ws/jobs`
  } catch {
    return null
  }
}

let state: JobsSnapshot = { jobs: [], totalActive: 0, connected: false }
const listeners = new Set<() => void>()
const waiters = new Map<string, { resolve: (j: JobInfo) => void; timer: ReturnType<typeof setTimeout> }>()
let ws: WebSocket | null = null
let wsOk = false
let pollOk = false
let lastMsgAt = 0
let retryTimer: ReturnType<typeof setTimeout> | null = null
let retryDelay = 2000
let pollTimer: ReturnType<typeof setInterval> | null = null

function emit() { listeners.forEach((l) => l()) }
function findJob(id: string) { return state.jobs.find((j) => j.job_id === id) }

function applySnapshot(jobs: JobInfo[] | undefined, totalActive: number | undefined) {
  // 응답 모양이 예상과 다르면(작업 API 가 없는 백엔드 등) 빈 목록으로 — 화면 전체가 멈추지 않게 (병합 후 e2e 에서 발견)
  state = { jobs: Array.isArray(jobs) ? jobs : [], totalActive: typeof totalActive === 'number' ? totalActive : 0, connected: true }
  emit()
  settleWaiters()
}

function settleWaiters() {
  for (const [id, w] of [...waiters]) {
    const j = findJob(id)
    if (j && (j.status === 'done' || j.status === 'failed')) {
      clearTimeout(w.timer)
      waiters.delete(id)
      w.resolve(j)
    }
  }
}

function scheduleRetry() {
  if (retryTimer) clearTimeout(retryTimer)
  retryTimer = setTimeout(() => { retryTimer = null; connect() }, retryDelay)
  retryDelay = Math.min(retryDelay * 2, 30000)
}

function connect() {
  if (ws) return
  const url = wsUrl()
  if (!url) return
  try {
    ws = new WebSocket(url)
  } catch {
    ws = null
    scheduleRetry()
    return
  }
  ws.onopen = () => {
    if (!ws) return
    retryDelay = 2000
    wsOk = true
    lastMsgAt = Date.now()
    state = { ...state, connected: true }
    emit()
    ws.send(JSON.stringify({ watch: 'all' }))
  }
  ws.onmessage = (e) => {
    try {
      const m = JSON.parse(String(e.data)) as { type: string; total_active: number; jobs: JobInfo[] }
      if (m.type !== 'jobs' || !Array.isArray(m.jobs)) return
      wsOk = true
      lastMsgAt = Date.now()
      applySnapshot(m.jobs, m.total_active)
    } catch { /* 깨진 프레임 무시 */ }
  }
  const down = () => {
    ws = null
    wsOk = false
    state = { ...state, connected: pollOk }
    emit()
    scheduleRetry()
  }
  ws.onclose = down
  ws.onerror = () => { try { ws?.close() } catch { /* 무시 */ } }
}

/** WS가 조용하면(3초 무소식) 폴링으로 메꾼다. 같은 서버 확정값이라 오염 없음. */
async function pollOnce() {
  if (wsOk && Date.now() - lastMsgAt < 3000) return
  try {
    const r: JobListResponse = await api.jobs()
    pollOk = true
    applySnapshot(r.items, r.total_active)
  } catch {
    pollOk = false
    if (!wsOk) {
      state = { ...state, connected: false }
      emit()
    }
  }
}

function ensurePoll() {
  if (pollTimer) return
  void pollOnce()
  pollTimer = setInterval(() => { void pollOnce() }, 2000)
}

/** 작업 완료(done/failed)까지 기다린다. WS·폴링 중 먼저 오는 쪽으로 풀리고, 타임아웃이면 MSG-04 로 reject */
export function waitForJob(jobId: string, timeoutMs: number): Promise<JobInfo> {
  const cur = findJob(jobId)
  if (cur && (cur.status === 'done' || cur.status === 'failed')) return Promise.resolve(cur)
  connect()
  ensurePoll()
  return new Promise<JobInfo>((resolve, reject) => {
    const timer = setTimeout(() => {
      waiters.delete(jobId)
      reject(new ApiError(MSG['MSG-04'], 'MSG-04', 'TIMEOUT', '제한 시간 초과'))
    }, timeoutMs)
    waiters.set(jobId, { resolve, timer })
  })
}

/** 업로드 작업이 문서와 연결될 때까지 기다린다 (HTTP 폴링, WS 무관).
 *  실패·소멸·타임아웃이면 reject. onTick 은 폴링할 때마다 최신 job 으로 부른다. */
export async function waitForJobLink(jobId: string, timeoutMs: number,
  onTick?: (j: JobInfo) => void): Promise<JobInfo> {
  const t0 = Date.now()
  for (;;) {
    let j: JobInfo
    try {
      j = await api.job(jobId)
    } catch (e) {
      const err = e as { code?: string }
      if (err?.code === 'HTTP_404' || err?.code === 'NOT_FOUND') throw e
      if (Date.now() - t0 > timeoutMs) throw e
      await new Promise((r) => setTimeout(r, 1000))
      continue
    }
    try { onTick?.(j) } catch { /* 무시 */ }
    if (j.status === 'failed' || j.error) {
      throw toApiError({ response: { data: { error: j.error ?? undefined }, status: 502 } }, 'MSG-04')
    }
    if (j.document_id != null) return j
    if (Date.now() - t0 > timeoutMs) {
      throw new ApiError(MSG['MSG-04'], 'MSG-04', 'TIMEOUT', '제한 시간 초과')
    }
    await new Promise((r) => setTimeout(r, 1000))
  }
}

function subscribe(l: () => void): () => void {
  listeners.add(l)
  connect()
  ensurePoll()
  return () => { listeners.delete(l) }
}

function getSnapshot(): JobsSnapshot { return state }

export function useJobs(): JobsSnapshot {
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
}
