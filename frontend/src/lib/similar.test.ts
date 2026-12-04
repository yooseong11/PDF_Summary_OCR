import { describe, expect, it } from 'vitest'
import type { SimilarItem } from '../api/types'
import { pickSimilarDocs } from './similar'

const item = (id: number, name: string, score: number): SimilarItem =>
  ({ document_id: id, file_name: name, created_at: '2026-12-01', keywords: [], score })

describe('pickSimilarDocs', () => {
  it('지금 보는 문서와 같은 파일(다시 올린 것)은 뺀다', () => {
    const r = pickSimilarDocs([item(2, 'a.pdf', 0.9), item(3, 'b.pdf', 0.8)], 'a.pdf')
    expect(r.map((x) => x.document_id)).toEqual([3])
  })
  it('같은 파일을 여러 번 올린 문서는 점수가 높은(먼저 나온) 하나만 남긴다', () => {
    const r = pickSimilarDocs([item(5, 'b.pdf', 0.8), item(4, 'b.pdf', 0.7), item(6, 'c.pdf', 0.6)], 'a.pdf')
    expect(r.map((x) => x.document_id)).toEqual([5, 6])
  })
  it('limit 건까지만, 유사도 순서는 그대로', () => {
    const items = Array.from({ length: 8 }, (_, i) => item(i + 1, `f${i}.pdf`, 0.9 - i * 0.05))
    const r = pickSimilarDocs(items, 'x.pdf', 3)
    expect(r.map((x) => x.document_id)).toEqual([1, 2, 3])
  })
  it('비슷한 문서가 없으면 빈 배열', () => {
    expect(pickSimilarDocs([item(1, 'a.pdf', 0.9)], 'a.pdf')).toEqual([])
  })
})
