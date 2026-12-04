import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, http } from './client'

// postStream 은 응답 누적 텍스트(xhr.responseText)에서 완성된 줄만 꺼낸다 — 서버가 보내는 NDJSON 을 흉내 낸다.
function mockStream(lines: object[]) {
  const text = lines.map((l) => JSON.stringify(l) + '\n').join('')
  return vi.spyOn(http, 'post').mockImplementation(async (_url, _body, config) => {
    const half = Math.floor(text.length / 2)               // 줄 중간에서 끊긴 조각도 처리하는지 본다
    config?.onDownloadProgress?.({ event: { target: { responseText: text.slice(0, half) } } } as never)
    config?.onDownloadProgress?.({ event: { target: { responseText: text } } } as never)
    return { data: text } as never
  })
}

afterEach(() => vi.restoreAllMocks())

describe('api.ask', () => {
  it('답변 조각을 onDelta 로 한 번씩 전달하고 마지막 줄의 결과를 돌려준다', async () => {
    const result = { answer: '가나다', citations: [{ page_no: 2, excerpt: '발췌' }], mode: 'retrieved', model: 'm' }
    const post = mockStream([
      { stage: 'answering', step: 'answer', page: 0, pages: 0, delta: '가나' },
      { stage: 'answering', step: 'answer', page: 0, pages: 0, delta: '다' },
      { done: true, result },
    ])
    const deltas: string[] = []
    const r = await api.ask(7, '질문', [{ q: '이전', a: '답' }], { onDelta: (t) => deltas.push(t) })
    expect(deltas).toEqual(['가나', '다'])
    expect(r).toEqual(result)
    expect(post.mock.calls[0][0]).toBe('/documents/7/ask?stream=1')
    expect(post.mock.calls[0][1]).toEqual({ question: '질문', history: [{ q: '이전', a: '답' }] })
  })

  it('서버가 보낸 오류 줄은 ApiError 로 던진다', async () => {
    mockStream([{ done: true, error: { code: 'AI_UNAVAILABLE', message: '요약 모델을 쓸 수 없습니다' } }])
    await expect(api.ask(7, '질문', [])).rejects.toMatchObject({ code: 'AI_UNAVAILABLE' })
  })

  it('결과 없이 끊긴 스트림은 오류다', async () => {
    mockStream([{ stage: 'answering', step: 'answer', page: 0, pages: 0, delta: '가' }])
    await expect(api.ask(7, '질문', [])).rejects.toBeTruthy()
  })
})
