import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import type { DocumentDetail } from '../api/types'
import { KeywordView } from './KeywordView'

// 좌표 없는 블록도 원문의 순서에 포함된다. 같은 순서의 다른 쪽·문서는 강조하지 않는다.
const doc = {
  document_id: 7,
  pages: [1, 2].map((page_no) => ({
    page_no, source: 'text_layer', text: '제목 본문',
    blocks: [
      { type: 'title', text: '제목', bbox: null },
      { type: 'text', text: `본문 ${page_no}`, bbox: [0, 0, 100, 100] },
    ],
  })),
  keywords: [],
  summary: { overview: '', key_points: [], conclusion: '' },
} as unknown as DocumentDetail

const render = (activeBlock: string | null) => renderToStaticMarkup(<KeywordView doc={doc} activeBlock={activeBlock} />)

describe('PDF 블록과 원문 연결', () => {
  it('좌표 없는 앞 블록에 영향받지 않고 해당 페이지의 본문만 강조한다', () => {
    const html = render('7:2:1')
    expect(html.match(/block-linked/g)).toHaveLength(1)
    expect(html).toMatch(/block-linked[^]*본문 2/)
    expect(html.indexOf('본문 1')).toBeLessThan(html.indexOf('block-linked'))
  })

  it('마우스가 벗어나거나 다른 문서의 블록이면 강조하지 않는다', () => {
    expect(render(null)).not.toContain('block-linked')
    expect(render('8:2:1')).not.toContain('block-linked')
  })
})
