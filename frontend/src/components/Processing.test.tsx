import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { Processing } from './Processing'

const base = { uploadPct: 100, extractKind: 'text' as const, startedAt: Date.now() }

describe('처리 진행 표시', () => {
  it('현재 분석 페이지와 전체 페이지를 표시한다', () => {
    const html = renderToStaticMarkup(<Processing {...base} stage="extracting"
      progress={{ phase: 'analyzing', page: 3, total: 10 }} />)
    expect(html).toContain('3 / 10페이지 분석 중')
  })
  it('부분 요약의 페이지 범위를 표시한다', () => {
    const html = renderToStaticMarkup(<Processing {...base} stage="summarizing"
      progress={{ phase: 'chunk_summary', pages: 'p.1~4', total: 10 }} />)
    expect(html).toContain('1–4페이지 부분 요약 중')
  })
  it('요약 단계에서는 이전 분석 상태를 표시하지 않는다', () => {
    const html = renderToStaticMarkup(<Processing {...base} stage="summarizing"
      progress={{ phase: 'ocr', page: 10, total: 10 }} />)
    expect(html).toContain('요약 중')
    expect(html).not.toContain('10 / 10페이지')
  })
})
