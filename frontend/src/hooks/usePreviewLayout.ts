import { useEffect, useRef, useState } from 'react'

// 미리보기 칸 폭 (Splitter) — 브라우저에 저장해 새로고침해도 유지
const PREVIEW_DEFAULT = 380
const PREVIEW_MIN = 240
const RESULT_MIN = 420            // 오른쪽 결과 영역 최소 폭
const PREVIEW_KEY = 'pdfbrief.previewWidth'

const PREVIEW_AUTO_RATIO = 0.3    // 직접 조절하지 않았으면 작업 영역 폭의 30% (큰 모니터에서 미리보기도 커짐)

function savedPreviewWidth(): number | null {
  const v = Number(localStorage.getItem(PREVIEW_KEY))
  return Number.isFinite(v) && v >= PREVIEW_MIN ? v : null
}

export function usePreviewLayout(showWorkspace: boolean) {
  const [previewW, setPreviewW] = useState(savedPreviewWidth)
  const [maxPreviewW, setMaxPreviewW] = useState(900)
  const [workspaceW, setWorkspaceW] = useState(0)
  const workspace = useRef<HTMLDivElement>(null)

  // 창 크기에 따라 미리보기 최대 폭 = 작업 영역 - 결과 영역 최소 폭
  useEffect(() => {
    const el = workspace.current
    if (!el) return
    const ro = new ResizeObserver(() => {
      setMaxPreviewW(Math.max(PREVIEW_MIN, el.clientWidth - RESULT_MIN - 16))
      setWorkspaceW(el.clientWidth)
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [showWorkspace])
  const autoPreviewW = Math.max(PREVIEW_DEFAULT, Math.round(workspaceW * PREVIEW_AUTO_RATIO))
  const changePreviewW = (w: number) => {
    if (w === autoPreviewW) {                          // 더블클릭(기본 폭) → 다시 화면 폭에 맞춰 자동
      setPreviewW(null)
      localStorage.removeItem(PREVIEW_KEY)
      return
    }
    setPreviewW(w)
    localStorage.setItem(PREVIEW_KEY, String(w))
  }
  const shownPreviewW = Math.min(previewW ?? autoPreviewW, maxPreviewW)

  return { previewMin: PREVIEW_MIN, autoPreviewW, changePreviewW, maxPreviewW, shownPreviewW, workspace }
}
