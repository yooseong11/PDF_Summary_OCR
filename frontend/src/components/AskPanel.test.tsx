import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import type { DocumentDetail } from '../api/types'
import { AppContext } from '../context/AppContext'
import { AskPanel } from './AskPanel'

const doc = { document_id: 7 } as unknown as DocumentDetail
const render = (active: boolean) => renderToStaticMarkup(
  <AppContext.Provider value={{ setPreviewPageRequest: () => {} } as never}>
    <AskPanel doc={doc} active={active} />
  </AppContext.Provider>)

describe('AskPanel 초기 화면', () => {
  it('탭이 활성일 때 안내·입력창을 보이고, 처음에는 대화가 없다', () => {
    const html = render(true)
    expect(html).not.toContain('hidden')
    expect(html).toContain('저장되지 않고')
    expect(html).toContain('aria-label="질문 입력"')
    expect(html).not.toContain('ask-turn')
  })

  it('다른 탭이면 숨기되 마운트는 유지한다', () => {
    expect(render(false)).toMatch(/<section[^>]*hidden/)
  })
})
