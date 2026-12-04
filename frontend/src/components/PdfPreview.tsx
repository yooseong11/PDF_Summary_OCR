// SCR-01 구성 요소 7: PDF 미리보기 (썸네일 목록 + 큰 화면, 썸네일 클릭 시 해당 페이지) — FR-02
// 오른쪽 위 +돋보기 → 확대 팝업 (ZoomModal). 칸 폭은 App 의 Splitter 로 조절.
// 추출 뒤에는 블록 겹쳐 보기(종류별 테두리 + 읽기 순서 번호)를 큰 화면에 표시 — 왼쪽 위 '블록 표시' 로 끄고 켬 (v0.14 ojh-sub)
import { useCallback, useEffect, useRef, useState } from 'react'
import type { PDFDocumentProxy } from 'pdfjs-dist'
import type { PageText } from '../api/types'
import type { BlockRef } from '../lib/blocks'
import { isHwp, isOffice, isPdf, isPreviewableImage } from '../lib/files'
import { loadPdf, renderPage } from '../lib/pdf'
import { ZoomModal } from './ZoomModal'

const THUMB_W = 72
const MAIN_W = 1400            // 큰 화면 렌더 폭 — Splitter 로 칸을 넓혀도 선명하게
const noop = () => undefined   // 이미지(1쪽)는 페이지 이동 없음 — 렌더마다 새 함수가 생기지 않게 밖에 둔다

/** 썸네일 한 장 — 목록에서 보일 때만 그린다 (쪽수가 많아도 모든 쪽을 보여주되 한꺼번에 렌더하지 않음) */
function Thumb({ doc, pageNo, active, onClick, root }: {
  doc: PDFDocumentProxy; pageNo: number; active: boolean; onClick: () => void; root: HTMLElement | null
}) {
  const ref = useRef<HTMLButtonElement>(null)
  const [src, setSrc] = useState<string | null>(null)
  useEffect(() => {
    const el = ref.current
    if (!el || src) return
    let alive = true
    const io = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) {
        io.disconnect()
        renderPage(doc, pageNo, THUMB_W * 2).then((u) => alive && setSrc(u)).catch(() => undefined)
      }
    }, { root, rootMargin: '300px 0px' })            // 화면에 들어오기 조금 전에 미리 그림
    io.observe(el)
    return () => { alive = false; io.disconnect() }
  }, [doc, pageNo, root, src])
  useEffect(() => {                                   // 큰 화면에서 쪽을 넘기면 목록도 따라감
    if (active) ref.current?.scrollIntoView({ block: 'nearest' })
  }, [active])
  return (
    <button ref={ref} className={`thumb${active ? ' active' : ''}`} onClick={onClick} title={`${pageNo}쪽`}>
      {src ? <img src={src} alt={`${pageNo}쪽`} /> : <div className="thumb-ph" />}
      <span>{pageNo}</span>
    </button>
  )
}

function ZoomButton({ onClick }: { onClick: () => void }) {
  return (
    <button type="button" className="zoom-btn" onClick={onClick} title="크게 보기" aria-label="크게 보기">
      <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
        <circle cx="10.5" cy="10.5" r="6.5" fill="none" stroke="currentColor" strokeWidth="2" />
        <path d="M15.5 15.5 21 21M10.5 7.5v6M7.5 10.5h6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
      </svg>
    </button>
  )
}

export function PdfPreview({ request, file, onInfo, overlayPages, onBlockHover, onBlockClick, highlightBlock, pageRequest }: {
  request?: { status: 'idle' | 'loading' } | { status: 'error'; message: string }
  file: File | null
  onInfo?: (i: { pages: number; needsOcr: boolean }) => void
  /** 추출 결과 쪽들 — 있으면 현재 쪽의 블록을 겹쳐 보여준다 */
  overlayPages?: PageText[] | null
  /** 둘 다 없으면 블록은 표시만 하고 누를 수 없다 (원문과 이을 결과가 없을 때) */
  onBlockHover?: (block: BlockRef | null) => void
  onBlockClick?: (block: BlockRef) => void
  /** 원문에서 마우스가 올라간 블록 — 지금 보는 쪽의 블록이면 상자 색을 바꾼다 */
  highlightBlock?: BlockRef | null
  /** 원문 블록 클릭 → 이 쪽으로 넘어간다 (seq 가 바뀔 때마다 이동) */
  pageRequest?: { page: number; seq: number } | null
}) {
  const [showBlocks, setShowBlocks] = useState(true)
  // 마우스와 키보드 초점을 따로 기억해, 한쪽이 빠져도 다른 쪽이 가리키는 블록은 계속 강조한다
  const [mouseBlock, setMouseBlock] = useState<BlockRef | null>(null)
  const [focusBlock, setFocusBlock] = useState<BlockRef | null>(null)
  const clearLinkedBlock = () => { setMouseBlock(null); setFocusBlock(null) }
  const interactive = !!onBlockClick
  const overlay = (pageNo: number) => {
    if (!showBlocks || !overlayPages) return null
    const blocks = overlayPages.find((p) => p.page_no === pageNo)?.blocks ?? []
    if (!blocks.length) return null
    return (
      <div className="block-overlay" aria-hidden={interactive ? undefined : true}>
        {blocks.map((b, i) => {
          if (!b.bbox) return null
          const [x1, y1, x2, y2] = b.bbox
          const ref: BlockRef = { page: pageNo, index: i }
          const common = {
            className: `block-box bbox-${b.type.toLowerCase()}${highlightBlock?.page === pageNo && highlightBlock.index === i ? ' source-linked' : ''}`,
            title: `${i + 1} · ${b.type}`,
            style: { left: `${x1 / 10}%`, top: `${y1 / 10}%`, width: `${(x2 - x1) / 10}%`, height: `${(y2 - y1) / 10}%` },
          }
          const num = <span className="block-num">{i + 1}</span>
          // key 에 쪽 번호를 넣어, 쪽을 넘기면 이전 쪽의 버튼(초점·마우스 상태 포함)을 재사용하지 않는다
          return interactive ? (
            <button type="button" key={`${pageNo}:${i}`} {...common}
              aria-label={`${pageNo}쪽 ${i + 1}번 블록 원문 보기`}
              onClick={() => onBlockClick(ref)}
              // 클릭으로 받은 초점은 무시한다 (마우스를 떼면 강조도 사라지게). 키보드(Tab) 초점만 강조에 쓴다
              onFocus={(e) => { if (e.currentTarget.matches(':focus-visible')) setFocusBlock(ref) }}
              onBlur={() => setFocusBlock(null)}
              onMouseEnter={() => setMouseBlock(ref)}
              onMouseLeave={() => setMouseBlock(null)}>
              {num}
            </button>
          ) : (
            <div key={`${pageNo}:${i}`} {...common}>{num}</div>
          )
        })}
      </div>
    )
  }
  const overlayToggle = overlayPages?.some((p) => (p.blocks ?? []).some((b) => b.bbox)) ? (
    <label className="muted small overlay-toggle" title="추출한 블록의 경계와 읽기 순서 표시">
      <input type="checkbox" checked={showBlocks} onChange={(e) => { setShowBlocks(e.target.checked); clearLinkedBlock() }} /> 블록 표시
    </label>
  ) : null
  const [doc, setDoc] = useState<PDFDocumentProxy | null>(null)
  const [thumbsBox, setThumbsBox] = useState<HTMLDivElement | null>(null)
  const [current, setCurrent] = useState(1)
  // 같은 요청(seq)은 한 번만 적용한다 — 문서가 다시 읽혀도 예전 클릭 위치로 되돌아가지 않게
  const handledSeq = useRef(0)
  useEffect(() => {
    if (!pageRequest || !doc || pageRequest.seq === handledSeq.current) return
    handledSeq.current = pageRequest.seq
    if (pageRequest.page >= 1 && pageRequest.page <= doc.numPages) setCurrent(pageRequest.page)
  }, [pageRequest, doc])
  // 지금 보이는 쪽의 블록만 강조한다. 쪽을 넘기거나(넘김 버튼·썸네일·확대 창 어느 경로든)
  // 블록 표시를 끄거나 버튼이 사라지면 남아 있던 마우스·초점 기록은 무시된다
  const pointed = mouseBlock ?? focusBlock
  const linkedBlock = interactive && showBlocks && pointed?.page === current ? pointed : null
  useEffect(() => { onBlockHover?.(linkedBlock) }, [linkedBlock, onBlockHover])
  const [big, setBig] = useState<string | null>(null)
  const [imgUrl, setImgUrl] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [zoom, setZoom] = useState(false)
  const closeZoom = useCallback(() => setZoom(false), [])

  // 파일을 읽는다 (파일이 바뀌면 부모가 key 를 바꿔 이 컴포넌트를 새로 만든다)
  useEffect(() => {
    let alive = true
    if (!file) return
    if (isHwp(file) || isOffice(file)) {                  // 업로드 전에는 그릴 수 없음 → 변환 후 App 이 PDF 로 바꿔 넘김
      onInfo?.({ pages: 1, needsOcr: false })
      return
    }
    if (!isPdf(file)) {
      onInfo?.({ pages: 1, needsOcr: true })            // 이미지는 항상 OCR
      if (isPreviewableImage(file)) {
        const url = URL.createObjectURL(file)
        setImgUrl(url)
        return () => { alive = false; URL.revokeObjectURL(url) }
      }
      return
    }
    loadPdf(file).then((l) => {
      if (!alive) return
      setDoc(l.doc)
      onInfo?.({ pages: l.pageCount, needsOcr: l.needsOcr })
    }).catch(() => alive && setError('미리보기를 만들 수 없는 PDF 입니다.'))
    return () => { alive = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [file])

  // 큰 화면 페이지
  useEffect(() => {
    let alive = true
    if (doc) renderPage(doc, current, MAIN_W).then((u) => alive && setBig(u)).catch(() => undefined)
    return () => { alive = false }
  }, [doc, current])

  if (request?.status === 'error') return <div className="preview empty" role="alert">{request.message}</div>
  if (request?.status === 'loading') return <div className="preview empty" role="status">원본 파일 불러오는 중…</div>
  if (!file) return <div className="preview empty">PDF 미리보기</div>
  if (error) return <div className="preview empty">{error}</div>
  if (isHwp(file) || isOffice(file)) {
    const office = isOffice(file)
    return (
      <div className="preview empty hwp-wait">
        <div>
          <div className="hwp-icon">{office ? 'Office' : 'HWP'}</div>
          <div>{office ? 'Office 문서는 바로 미리볼 수 없습니다.' : '한글 문서는 바로 미리볼 수 없습니다.'}</div>
          <div className="muted small">시작하기를 누르면 PDF 로 변환한 화면이 여기에 나옵니다.</div>
        </div>
      </div>
    )
  }

  if (!isPdf(file)) {
    return (
      <div className="preview" onMouseLeave={() => setMouseBlock(null)}>
        {imgUrl ? (
          <div className="preview-main">
            <ZoomButton onClick={() => setZoom(true)} />
            {overlayToggle}
            <div className="preview-scroll">
              <div className="preview-stage"><img className="preview-big" src={imgUrl} alt={file.name} />{overlay(1)}</div>
            </div>
          </div>
        ) : <div className="preview empty">이 형식(TIFF)은 브라우저 미리보기를 지원하지 않습니다.</div>}
        {zoom && imgUrl && <ZoomModal title={file.name} doc={null} imageUrl={imgUrl} page={1} onPage={noop} onClose={closeZoom} />}
      </div>
    )
  }

  return (
    <div className="preview" onMouseLeave={() => setMouseBlock(null)}>
      {doc && (
        <div className="thumbs" ref={setThumbsBox}>
          {Array.from({ length: doc.numPages }, (_, i) => (
            <Thumb key={i} doc={doc} pageNo={i + 1} active={current === i + 1} onClick={() => setCurrent(i + 1)} root={thumbsBox} />
          ))}
        </div>
      )}
      <div className="preview-main">
        {big && <ZoomButton onClick={() => setZoom(true)} />}
        {big && overlayToggle}
        <div className="preview-scroll">
          {big ? (
            <div className="preview-stage"><img className="preview-big" src={big} alt={`${current}쪽`} />{overlay(current)}</div>
          ) : <div className="muted center">불러오는 중…</div>}
        </div>
        {doc && (
          <div className="pager">
            <button className="btn sm" disabled={current <= 1} onClick={() => setCurrent((c) => c - 1)}>‹</button>
            <span>{current} / {doc.numPages}</span>
            <button className="btn sm" disabled={current >= doc.numPages} onClick={() => setCurrent((c) => c + 1)}>›</button>
          </div>
        )}
      </div>
      {zoom && doc && <ZoomModal title={file.name} doc={doc} imageUrl={null} page={current} onPage={setCurrent} onClose={closeZoom} />}
    </div>
  )
}
