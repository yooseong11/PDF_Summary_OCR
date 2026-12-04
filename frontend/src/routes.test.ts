import { describe, expect, it } from 'vitest'
import { documentUrl, parseRoute } from './routes'

describe('document routes', () => {
  it('restores document and summary mode from a shareable URL', () => {
    const url = new URL(documentUrl(42, 'sections'), 'https://example.test')
    expect(parseRoute(url.pathname, url.search)).toEqual({ kind: 'detail', id: 42, mode: 'sections' })
    expect(parseRoute('/documents/42', '')).toEqual({ kind: 'detail', id: 42, mode: null })
  })
  it('matches home and document list', () => {
    expect(parseRoute('/', '')).toEqual({ kind: 'home' })
    expect(parseRoute('/documents/', '')).toEqual({ kind: 'list' })
  })
  it.each(['/documents/0', '/documents/-1', '/documents/no', '/documents/9007199254740992', '/unknown'])('rejects invalid path %s', (path) => {
    expect(parseRoute(path, '')).toEqual({ kind: 'missing' })
  })
  it('rejects unsupported summary mode', () => {
    expect(parseRoute('/documents/1', '?mode=invalid')).toEqual({ kind: 'missing' })
  })
})
