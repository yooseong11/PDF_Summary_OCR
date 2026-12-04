import type { SummaryMode } from './api/types'

type AppRoute = { kind: 'home' } | { kind: 'list' } | { kind: 'detail'; id: number; mode: SummaryMode | null } | { kind: 'missing' }

export function documentUrl(id: number, mode?: SummaryMode | null) {
  return `/documents/${id}${mode ? `?mode=${mode}` : ''}`
}

export function parseRoute(pathname: string, search: string): AppRoute {
  const path = pathname.replace(/\/$/, '') || '/'
  if (path === '/') return { kind: 'home' }
  if (path === '/documents') return { kind: 'list' }
  const match = /^\/documents\/([1-9]\d*)$/.exec(path)
  if (!match || !Number.isSafeInteger(Number(match[1]))) return { kind: 'missing' }
  const mode = new URLSearchParams(search).get('mode')
  if (mode !== null && mode !== 'default' && mode !== 'sections') return { kind: 'missing' }
  return { kind: 'detail', id: Number(match[1]), mode }
}
