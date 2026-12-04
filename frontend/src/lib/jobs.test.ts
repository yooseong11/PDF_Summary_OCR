import { describe, expect, it } from 'vitest'
import { findActiveJob, isFollowableJob, isPillJob, jobBadge, jobsByDoc, jobsSnapshotDiff } from './jobs'
import type { JobInfo } from '../api/types'

const j = (over: Partial<JobInfo> = {}): JobInfo => ({
  job_id: 'a', document_id: 1, file_name: 'r.pdf', mode: 'default', llm: 'local',
  status: 'queued', progress: null, result: null, error: null,
  created_at: 1, started_at: null, finished_at: null, ...over,
})

describe('jobs helpers', () => {
  it('문서별 진행중 1건 (방식 일치 우선, 없으면 먼저 만든 것)', () => {
    const rows = [j({ job_id: 'b', created_at: 2 }), j({ job_id: 'a', created_at: 1 }),
      j({ job_id: 'c', status: 'done' })]
    expect(findActiveJob(rows, 1)?.job_id).toBe('a')
    expect(findActiveJob(rows, 1, 'sections')?.job_id).toBe('a')   // 방식 지정해도 같은 방식 없으면 먼저 만든 것
    expect(findActiveJob(rows, 99)).toBeNull()
    // 같은 문서의 다른 방식은 엉뚱하게 따라가지 않음
    const modes = [j({ job_id: 'def', mode: 'default', created_at: 1 }), j({ job_id: 'sec', mode: 'sections', created_at: 2 })]
    expect(findActiveJob(modes, 1, 'sections')?.job_id).toBe('sec')
    expect(findActiveJob(modes, 1, 'default')?.job_id).toBe('def')
  })

  it('스냅샷 diff: 새 작업·상태 변경·문서 연결만 true', () => {
    const prev = new Map<string, string>()
    const a = j({ job_id: 'a', status: 'queued', document_id: null })
    expect(jobsSnapshotDiff(prev, [a])).toBe(true)          // 새 작업
    expect(jobsSnapshotDiff(prev, [a])).toBe(false)        // 변화 없음
    const aRun = { ...a, status: 'running' as const }
    expect(jobsSnapshotDiff(prev, [aRun])).toBe(true)      // 상태 변경
    const aDoc = { ...aRun, document_id: 7 }
    expect(jobsSnapshotDiff(prev, [aDoc])).toBe(true)      // 문서 연결
    expect(jobsSnapshotDiff(prev, [aDoc])).toBe(false)
    expect(jobsSnapshotDiff(prev, [])).toBe(false)          // 사라짐은 조용히 정리
    expect(prev.size).toBe(0)
  })

  it('문서별 목록은 진행중 작업을 문서에 묶는다', () => {
    const m = jobsByDoc([
      j({ job_id: 'a', status: 'running', document_id: 1 }),
      j({ job_id: 'b', status: 'queued', document_id: 1 }),
      j({ job_id: 'u', status: 'uploading', document_id: null }),
      j({ job_id: 'd', status: 'done', document_id: 2 }),
    ])
    expect(m.get(1)?.map((x) => x.job_id)).toEqual(['a', 'b'])
    expect(m.has(2)).toBe(false)   // 완료분은 목록 뱃지 대상이 아님
  })

  it('서버 작업 분류: 알약은 업로드부터, 이어보기는 문서 연결된 요약만', () => {
    expect(isPillJob(j({ status: 'uploading', document_id: null }))).toBe(true)
    expect(isPillJob(j({ status: 'extracting', document_id: null }))).toBe(true)
    expect(isPillJob(j({ status: 'extracted' }))).toBe(false)
    expect(isPillJob(j({ status: 'queued' }))).toBe(true)
    expect(isFollowableJob(j({ status: 'uploading', document_id: null }))).toBe(false)
    expect(isFollowableJob(j({ status: 'queued' }))).toBe(true)
    // 문서 없는 업로드 작업은 이어보기 대상에서 제외
    const rows2 = [j({ job_id: 'u', status: 'uploading', document_id: null }),
      j({ job_id: 'q', status: 'queued', document_id: 7 })]
    expect(findActiveJob(rows2, 7)?.job_id).toBe('q')
    expect(findActiveJob(rows2, 999)).toBeNull()
  })

  it('대기·구간 뱃지', () => {
    // 병합 후 형식 (IF-02 ?stream=1 과 같은 step/page/pages)
    expect(jobBadge(j({ status: 'running', progress: { stage: 'summarizing', step: 'section', page: 2, pages: 5 } }), 0))
      .toBe('요약중 2/5구간')
    expect(jobBadge(j({ status: 'running', progress: { stage: 'summarizing', step: 'note', page: 1, pages: 3 } }), 0))
      .toBe('요약중 1/3묶음')
    expect(jobBadge(j({ status: 'running', progress: { stage: 'summarizing', step: 'final', page: 0, pages: 0 } }), 0))
      .toBe('최종 요약 작성중')
    expect(jobBadge(j({ status: 'queued' }), 1)).toBe('대기 2번째')
    expect(jobBadge(j({ status: 'running', progress: { stage: 'summarizing', section: 2, sections: 8 } }), 0))
      .toBe('요약중 2/8구간')
    expect(jobBadge(j({ status: 'running', progress: { stage: 'summarizing', part: 1, parts: 3 } }), 0))
      .toBe('요약중 1/3묶음')
    expect(jobBadge(j({ status: 'running', progress: { stage: 'uploading' } }), 0)).toBe('업로드중')
    expect(jobBadge(j({ status: 'running', progress: { stage: 'extracting' } }), 0)).toBe('추출중')
    expect(jobBadge(j({ status: 'running', progress: { stage: 'extracting', step: 'convert', page: 0, pages: 0 } }), 0))
      .toBe('변환중…')
    expect(jobBadge(j({ status: 'running', progress: { stage: 'extracting', step: 'ocr', page: 3, pages: 10 } }), 0))
      .toBe('글자 인식중… 3/10쪽')
    expect(jobBadge(j({ status: 'running', progress: { stage: 'extracting', step: 'figures', page: 2, pages: 5 } }), 0))
      .toBe('그림·표 읽는 중… 2/5그림')
  })
})
