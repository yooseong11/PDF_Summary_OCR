import { describe, expect, it } from 'vitest'
import { deleteConfirm, similarCoverageNote } from './messages'

describe('deleteConfirm (v0.22 요약 결과 삭제 확인)', () => {
  it('같은 업로드에 다른 결과가 남으면 무엇이 남는지와 파일 유지를 안내', () => {
    const m = deleteConfirm('보고서.pdf', 'sections', '12-02 14:31', ['default', 'sections'])
    expect(m).toContain("'보고서.pdf' (12-02 14:31 업로드) 의 구간별 요약 결과")
    expect(m).toContain("이 업로드에 '기본' 결과가 남으므로")
    expect(m).not.toContain('함께 지워집니다')
  })
  it('그 업로드의 마지막 결과면 파일까지 지워지고, 같은 이름의 다른 업로드는 영향 없음', () => {
    const m = deleteConfirm('보고서.pdf', 'default', '12-02 09:10', ['default'])
    expect(m).toContain('업로드한 파일(변환 PDF 포함)')
    expect(m).toContain('같은 이름의 다른 업로드에는 영향이 없습니다')
  })
  it('요약 전 문서', () => {
    expect(deleteConfirm('보고서.pdf', null, '12-02 09:10', [])).toContain('(요약 전)')
  })
})

describe('similarCoverageNote (v0.26 유사 검색에서 빠진 문서 안내)', () => {
  it('모두 색인됐거나 요약된 문서가 없으면 안내 없음', () => {
    expect(similarCoverageNote(37, 37, 0)).toBeNull()
    expect(similarCoverageNote(0, 0, 0)).toBeNull()
  })
  it('실패로 빠진 문서 수를 알림', () => {
    expect(similarCoverageNote(37, 30, 7)).toBe(
      "요약된 문서 37건 중 30건만 유사 검색 대상입니다 (색인 실패 7건). '키워드 검색' 목록에서 문서를 열어 '다시 색인' 을 누르면 다시 시도합니다.")
  })
  it('실패 기록이 없는(예전) 누락도 알림', () => {
    expect(similarCoverageNote(10, 8, 1)).toContain('색인 실패 1건, 색인 없음·진행 중 1건')
    expect(similarCoverageNote(5, 3, 0)).toContain('색인 없음·진행 중 2건')
  })
})
