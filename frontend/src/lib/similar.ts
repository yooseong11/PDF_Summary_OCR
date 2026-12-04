import type { SimilarItem } from '../api/types'

/** "비슷한 문서" 목록: 같은 파일(이름)을 여러 번 올린 문서는 점수가 가장 높은 하나만, 지금 보는 문서와 같은 파일은 뺀다.
 *  items 는 서버가 유사도 높은 순으로 준다. */
export function pickSimilarDocs(items: SimilarItem[], currentName: string, limit = 5): SimilarItem[] {
  const seen = new Set<string>([currentName])
  const out: SimilarItem[] = []
  for (const it of items) {
    if (seen.has(it.file_name)) continue
    seen.add(it.file_name)
    out.push(it)
    if (out.length >= limit) break
  }
  return out
}
