// 작업 큐 순수 헬퍼 (테스트 가능 부분). 렌더는 JobPill 이, 구독은 useJobs 가 담당.
import type { JobInfo, SummaryMode } from '../api/types'

/** 알약에 띄우는 상태: 업로드·추출·대기·요약 실행중 (서버 확정분만) */
export const isPillJob = (j: JobInfo) =>
  j.status === 'uploading' || j.status === 'extracting' || j.status === 'waiting'
  || j.status === 'queued' || j.status === 'running'

/** 대기열(요약 대기 + 추출 대기, 생성순). 알약·목록의 `대기 N번째` 표시용 */
export function waitList(jobs: JobInfo[]): JobInfo[] {
  return jobs
    .filter((j) => j.status === 'queued' || j.status === 'waiting')
    .sort((a, b) => a.created_at - b.created_at)
}

/** 대기열에서의 순서 (0부터). 대기열 밖이면 -1 */
export function waitIndex(jobs: JobInfo[], job: JobInfo): number {
  return waitList(jobs).findIndex((j) => j.job_id === job.job_id)
}

/** 이어보기 대상 (요약 대기·실행중 + 문서 연결됨) */
export const isFollowableJob = (j: JobInfo) =>
  (j.status === 'queued' || j.status === 'running') && j.document_id != null

/** 문서의 진행중 작업 1건. mode 가 있으면 그 방식 우선, 없으면 가장 먼저 만든 것.
 *  같은 문서에 기본·구간별이 따로 돌 때 엉뚱한 쪽을 따라가는 걸 막는다. */
export function findActiveJob(jobs: JobInfo[], document_id: number, mode?: SummaryMode | null): JobInfo | null {
  const cands = jobs.filter((j) => isFollowableJob(j) && j.document_id === document_id)
  if (cands.length === 0) return null
  if (mode) {
    const m = cands.find((j) => j.mode === mode)
    if (m) return m
  }
  cands.sort((a, b) => a.created_at - b.created_at)
  return cands[0]
}

/** 문서별 진행중 작업 목록 (문서 목록 행의 실시간 뱃지용). 문서 미연결(업로드중)은 제외. */
export function jobsByDoc(jobs: JobInfo[]): Map<number, JobInfo[]> {
  const m = new Map<number, JobInfo[]>()
  for (const j of jobs) {
    if (!isPillJob(j) || j.document_id == null) continue
    const arr = m.get(j.document_id)
    if (arr) arr.push(j)
    else m.set(j.document_id, [j])
  }
  for (const arr of m.values()) arr.sort((a, b) => a.created_at - b.created_at)
  return m
}

/** WS 스냅샷 diff: 새 작업·상태 변경·문서 연결을 감지한다. prev 를 그 자리에서 갱신하고
 *  목록 새로고침이 필요하면 true (호출자가 쿨다운·탭 판단). */
export function jobsSnapshotDiff(prev: Map<string, string>, jobs: JobInfo[]): boolean {
  let changed = false
  const seen = new Set<string>()
  for (const j of jobs) {
    seen.add(j.job_id)
    const sig = `${j.status}|${j.document_id ?? ''}`
    if (prev.get(j.job_id) !== sig) {
      prev.set(j.job_id, sig)
      changed = true
    }
  }
  for (const id of [...prev.keys()]) if (!seen.has(id)) prev.delete(id)   // 스냅샷에서 빠진 건 조용히 정리
  return changed
}

/** 진행 단계 동사: 서버 작업 상태 그대로 */
function stageVerb(j: Pick<JobInfo, 'status' | 'progress'>): string {
  if (j.status === 'queued' || j.status === 'waiting') return '대기중'
  if (j.status === 'uploading') return '업로드중'
  if (j.status === 'extracting') return '추출중'
  if (j.status === 'extracted') return '추출됨'
  if (j.status !== 'running') return '요약중'
  const s = j.progress?.stage
  if (s === 'uploading') return '업로드중'
  if (s === 'extracting') return '추출중'
  return '요약중'
}

/** 추출 단계별 짧은 문구 (Processing.tsx STEP_LABEL·EXTRACT_LABEL 과 같은 말) */
const STEP_TEXT: Record<string, string> = {
  convert: '변환중', text: '텍스트 읽는 중', ocr: '글자 인식중', figures: '그림·표 읽는 중',
}

/** 진행중 상태의 세부 문구: 변환중… 3/10쪽 · 요약중 2/8구간 · 요약중 1/3묶음 */
export function stageDetail(j: Pick<JobInfo, 'status' | 'progress'>): string {
  const v = stageVerb(j)
  const p = j.progress
  if (!p) return v
  if (v === '추출중' && p.step && STEP_TEXT[p.step]) {
    const unit = p.step === 'figures' ? '그림' : '쪽'
    const where = typeof p.page === 'number' && typeof p.pages === 'number' && p.pages > 0
      ? ` ${p.page}/${p.pages}${unit}` : ''
    return `${STEP_TEXT[p.step]}${where ? `…${where}` : '…'}`
  }
  if (v === '요약중') {
    // 요약 진행 (IF-02 ?stream=1 과 같은 형식): note 조각 메모 · section 구간 · final 최종 요약
    const n = typeof p.page === 'number' && typeof p.pages === 'number' && p.pages > 0 ? `${p.page}/${p.pages}` : ''
    if (p.step === 'section' && n) return `요약중 ${n}구간`
    if (p.step === 'note' && n) return `요약중 ${n}묶음`
    if (p.step === 'final') return '최종 요약 작성중'
    // 예전 형식 (sud-ws v0.25 서버)
    if (typeof p.section === 'number' && typeof p.sections === 'number' && p.sections > 0)
      return `요약중 ${p.section}/${p.sections}구간`
    if (typeof p.part === 'number' && typeof p.parts === 'number' && p.parts > 0)
      return `요약중 ${p.part}/${p.parts}묶음`
  }
  return v
}

/** 진행중 뱃지 문구: 대기 N번째 / 세부 진행률 */
export function jobBadge(j: JobInfo, queueIndex: number): string {
  if (j.status === 'queued' || j.status === 'waiting') return queueIndex > 0 ? `대기 ${queueIndex + 1}번째` : '대기중'
  return stageDetail(j)
}
