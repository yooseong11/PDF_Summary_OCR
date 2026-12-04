// SCR-04 키워드 분류 결과: 분류별 색 칩 · 범례 · 원문 하이라이트 · 칩 클릭 → 강조 + 원문 위치 이동 (FR-05, FR-08)
import { useEffect, useMemo, useRef, useState } from 'react'
import type { DocumentDetail } from '../api/types'
import { blockId, blockLabel, type BlockRef } from '../lib/blocks'
import { categoryColors, firstOccurrences } from '../lib/keywords'
import { splitTableSegments, type MdSeg } from '../lib/markdown'
import { Highlighted } from './Highlighted'

/** 원문 패널(box) 안에서 target 이 위쪽 1/3 지점에 오도록 부드럽게 스크롤 */
function scrollIntoPane(box: HTMLElement, target: HTMLElement) {
  const top = target.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop
  box.scrollTo({ top: Math.max(0, top - box.clientHeight / 3), behavior: 'smooth' })
}

export function KeywordView({ doc, activeBlock, blockNavigation, onNavigated, onSourceHover, onSourceSelect }: {
  doc: DocumentDetail
  activeBlock?: string | null
  /** PDF 블록 클릭으로 들어온 이동 요청 — 한 번 스크롤하면 onNavigated 로 비운다 (탭을 다시 열 때 또 이동하지 않게) */
  blockNavigation?: { id: string } | null
  onNavigated?: () => void
  /** 원문 블록에 마우스가 올라가면 그 블록, 벗어나면 null — 미리보기가 같은 쪽이면 상자 색을 바꾼다 */
  onSourceHover?: (block: BlockRef | null) => void
  /** 원문 블록을 누르면 그 블록의 쪽 번호 — 미리보기가 그 쪽으로 넘어간다 (글자를 드래그해 고른 경우는 제외) */
  onSourceSelect?: (page: number) => void
}) {
  const [selected, setSelected] = useState<number | null>(null)
  const original = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const box = original.current
    if (!box || !blockNavigation) return
    const target = box.querySelector<HTMLElement>(`[data-block-id="${CSS.escape(blockNavigation.id)}"]`)
    if (target) {
      scrollIntoPane(box, target)
      target.classList.add('block-landed')                  // 이동한 블록을 잠깐 강조 (질문하기 근거에서 넘어올 때 위치를 알아보도록)
      window.setTimeout(() => target.classList.remove('block-landed'), 2000)   // onNavigated 가 요청을 비워 효과가 다시 돌므로 정리 함수에 두지 않는다
    }
    onNavigated?.()
  }, [blockNavigation, onNavigated])
  const colors = useMemo(() => categoryColors(doc.keywords), [doc.keywords])

  const byCategory = useMemo(() => {
    const m = new Map<string, number[]>()
    doc.keywords.forEach((k, i) => m.set(k.category, [...(m.get(k.category) ?? []), i]))
    return m
  }, [doc.keywords])

  // 칩 클릭 → 원문 패널에서 키워드가 처음 나온 곳(없으면 등장 페이지)으로 스크롤하고 잠깐 강조
  const [flash, setFlash] = useState<{ kw: number; page: number | null } | null>(null)
  const jump = (kw: number) => {
    const box = original.current
    const mark = document.getElementById(`orig-kw-${kw}`)
    const target = mark ?? document.getElementById(`orig-page-${doc.keywords[kw].pages[0]}`)
    if (!box || !target) return
    scrollIntoPane(box, target)
    setFlash({ kw, page: mark ? null : doc.keywords[kw].pages[0] ?? null })
    setTimeout(() => setFlash(null), 1400)
  }
  // 칩: 같은 칩을 다시 누르면 전체 보기, 새로 누르면 그 키워드만 강조하고 원문의 첫 위치로 이동
  const toggle = (i: number) => {
    if (selected === i) { setSelected(null); return }
    setSelected(i)
    jump(i)
  }

  // 원문 표시 단위: 쪽 → 블록(제목·본문·표·그림) → 글 조각·표 칸. 키워드 첫 위치는 이 표시 순서대로 계산한다
  // (블록이 없는 쪽 = 빈 쪽·v0.13 이전 문서는 쪽 텍스트 한 덩어리)
  type Cell = { text: string; firsts: Set<number> }
  type SegView = { kind: 'text'; text: string; firsts: Set<number> } | { kind: 'table'; head: Cell[]; rows: Cell[][] }
  const orig = useMemo((): { type: string; rescued: boolean; segs: SegView[] }[][] => {
    const pages = doc.pages.map((p) => {
      const blocks = p.blocks?.length ? p.blocks : [{ type: '', text: p.text, bbox: null, rescued: false }]
      return blocks.map((b) => ({ type: b.type, rescued: b.rescued === true, segs: b.text ? splitTableSegments(b.text) : [] as MdSeg[] }))
    })
    const units: string[] = []
    for (const pg of pages) for (const b of pg) for (const sg of b.segs) {
      if (sg.kind === 'text') units.push(sg.text)
      else units.push(...sg.head, ...sg.rows.flat())
    }
    const all = firstOccurrences(units, doc.keywords)
    let k = 0
    const take = (): Set<number> => all[k++]
    return pages.map((pg) => pg.map((b) => ({
      type: b.type,
      rescued: b.rescued,
      segs: b.segs.map((sg): SegView => sg.kind === 'text'
        ? { ...sg, firsts: take() }
        : { ...sg, head: sg.head.map((text) => ({ text, firsts: take() })), rows: sg.rows.map((r) => r.map((text) => ({ text, firsts: take() }))) }),
    })))
  }, [doc])
  return (
    <div className="keywords">
      <div className="chip-bar">
        <div className="chips">
          {[...byCategory.entries()].map(([cat, idxs]) => idxs.map((i) => {
            const c = colors.get(cat)!
            const k = doc.keywords[i]
            return (
              <button
                key={i}
                className={`chip${selected === i ? ' on' : ''}${selected !== null && selected !== i ? ' dim' : ''}`}
                style={{ background: c.bg, color: c.fg, borderColor: c.fg }}
                onClick={() => toggle(i)}
                title={`${cat} · ${k.pages.length ? `p.${k.pages.join(', ')}` : '원문에서 정확히 일치하는 표현 없음'}\n클릭하면 이 키워드만 강조하고 원문의 첫 위치로 이동, 다시 누르면 전체`}
              >
                <span className="chip-no">{i + 1}</span>{k.word}
              </button>
            )
          }))}
        </div>
        <div className="legend">
          {[...colors.entries()].map(([cat, c]) => (
            <span key={cat}><i style={{ background: c.bg, borderColor: c.fg }} />{cat}</span>
          ))}
        </div>
      </div>

      <div className="keyword-source">
        <div className="pane">
          <div className="pane-title">원문</div>
          <div className="pane-body" ref={original}>
            {doc.pages.map((p, pi) => (
              <section key={p.page_no} id={`orig-page-${p.page_no}`} className={`page-text${flash?.page === p.page_no ? ' flash' : ''}`}>
                <div className="page-label">p.{p.page_no}{p.source === 'ocr' && <span className="badge">OCR</span>}</div>
                {orig[pi].map((b, bi) => {
                  const id = blockId(doc.document_id, { page: p.page_no, index: bi })
                  return (
                  <div key={bi} data-block-id={id}
                    onMouseEnter={onSourceHover && (() => onSourceHover({ page: p.page_no, index: bi }))}
                    onMouseLeave={onSourceHover && (() => onSourceHover(null))}
                    onClick={onSourceSelect && (() => { if (window.getSelection()?.isCollapsed ?? true) onSourceSelect(p.page_no) })}
                    className={`${b.type ? `ocr-block ocr-${b.type.toLowerCase()}` : 'pre'}${activeBlock === id ? ' block-linked' : ''}`}>
                    {b.type && <span className="badge block-type">{blockLabel(b.type)}</span>}
                    {b.rescued && <span className="badge rescued" title="그림 읽기 모델(Surya)이 그래프·표에서 읽은 내용 — 수치는 원본과 확인하세요">그림 판독</span>}
                    {b.segs.length === 0 && b.type ? (
                      <span className="muted small">(글자를 읽지 못한 {blockLabel(b.type)} 영역)</span>
                    ) : b.segs.map((sg, si) => {
                      const hl = (text: string, firsts: Set<number>, key: string | number) => (
                        <Highlighted key={key} text={text} keywords={doc.keywords} colors={colors} selected={selected}
                          firstId={(kw) => `orig-kw-${kw}`} firsts={firsts} flash={flash?.page === null ? flash.kw : null} />
                      )
                      return sg.kind === 'text' ? hl(sg.text, sg.firsts, si) : (
                        <div key={si} className="md-table-wrap">
                          <table className="md-table">
                            <thead><tr>{sg.head.map((c, ci) => <th key={ci}>{hl(c.text, c.firsts, ci)}</th>)}</tr></thead>
                            <tbody>{sg.rows.map((r, ri) => (
                              <tr key={ri}>{r.map((c, ci) => <td key={ci}>{hl(c.text, c.firsts, ci)}</td>)}</tr>
                            ))}</tbody>
                          </table>
                        </div>
                      )
                    })}
                  </div>
                  )
                })}
              </section>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
