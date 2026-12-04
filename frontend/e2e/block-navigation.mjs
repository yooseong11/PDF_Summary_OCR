// 백엔드 호출을 모두 대체해 기존 DB·모델에 영향을 주지 않는 블록 이동 회귀 검증.
import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
// CHROME_PATH 로 브라우저를, SAMPLE_PDF 로 미리보기 파일을 바꿀 수 있다 (기본값: macOS Chrome · 저장소의 벤치 샘플)
const executablePath = process.env.CHROME_PATH ?? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const samplePdf = process.env.SAMPLE_PDF ?? path.resolve(import.meta.dirname, '../../bench/samples/ko_report.pdf')
const browser = await chromium.launch({ executablePath, headless: true })
try {
  const page = await browser.newPage({ viewport: { width: 1400, height: 900 } })
  const errors = []
  page.on('pageerror', (error) => errors.push(String(error)))
  const blocks = Array.from({ length: 50 }, (_, i) => ({ type: 'text', text: `본문 ${i + 1}: 테스트 문단입니다.\n두 번째 줄입니다.`, bbox: i === 49 ? [100, 700, 800, 800] : null }))
  const doc = { document_id: 7, file_name: 'ko_report.pdf', file_size: 100, file_type: 'pdf', page_count: 2, created_at: '2026-12-01', ocr_used: false, ocr_model: null, text: '', pages: [{ page_no: 1, source: 'text_layer', text: '', blocks }], summary: { overview: '요약', key_points: [], conclusion: '' }, keywords: [], llm: 'local', llm_model: 'test' }
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()   // 개발 서버의 /src/api/*.ts 모듈은 그대로 받는다
    if (url.pathname.endsWith('/file')) return route.fulfill({ contentType: 'application/pdf', body: fs.readFileSync(samplePdf) })
    let json
    if (url.pathname === '/api/config') json = { max_upload_mb: 20, allowed_exts: ['.pdf'], ai_timeout_s: 300, page_size: 10, ai: { mode: 'fake', ocr: [], llm: { local: { name: 'test', available: true, reason: null } }, embedding: null } }
    else if (url.pathname === '/api/documents/7') json = doc
    else if (url.pathname === '/api/documents') json = { items: [{ document_id: 7, file_name: doc.file_name, created_at: doc.created_at, keywords: [] }], total: 1, page: 1, page_size: 10 }
    else return route.fulfill({ status: 404, json: {} })
    return route.fulfill({ json })
  })
  await page.goto(process.env.APP_URL ?? 'http://127.0.0.1:3000')
  await page.getByRole('link', { name: '문서 목록', exact: true }).click()
  await page.getByText(doc.file_name, { exact: true }).click()
  const block = page.getByRole('button', { name: '1쪽 50번 블록 원문 보기' })
  await block.waitFor()
  await block.click()
  await page.waitForFunction(() => document.querySelector('.result-tabs button.active')?.textContent === '키워드')
  const target = page.locator('[data-block-id="7:1:49"]')
  await page.waitForFunction(() => {
    const target = document.querySelector('[data-block-id="7:1:49"]')
    const box = target?.closest('.pane-body')
    if (!target || !box) return false
    const r = target.getBoundingClientRect(), b = box.getBoundingClientRect()
    return box.scrollTop > 0 && r.top >= b.top && r.bottom <= b.bottom
  })
  assert.equal(await target.evaluate((el) => getComputedStyle(el).boxShadow), 'none')
  // 클릭한 뒤 마우스를 치우면 원문 강조도 사라진다 (클릭으로 받은 초점은 강조를 붙잡지 않음)
  await page.mouse.move(5, 5)
  await page.waitForFunction(() => !document.querySelector('.block-linked'))
  // 보이기 시작한 뒤에도 부드러운 스크롤이 이어지므로, 멈출 때까지 기다린 뒤 다음 단계로 간다
  // (도중에 scrollTop 을 바꾸면 남은 애니메이션이 다음 스크롤을 끊어 테스트가 들쭉날쭉해진다)
  await target.evaluate((el) => new Promise((done) => {
    const box = el.closest('.pane-body')
    let last = -1, still = 0
    const tick = () => { still = box.scrollTop === last ? still + 1 : 0; last = box.scrollTop; still >= 10 ? done() : requestAnimationFrame(tick) }
    tick()
  }))
  // 같은 영역을 다시 눌러도 이동하며, 키보드 Enter로도 동작한다.
  await target.evaluate((el) => { el.closest('.pane-body').scrollTop = 0 })
  await block.focus()
  await page.keyboard.press('Enter')
  await page.waitForFunction(() => document.querySelector('.keywords .pane-body')?.scrollTop > 100)
  // 이동 요청은 한 번만 쓰인다: 요약 탭에 갔다가 돌아와도 다시 스크롤하지 않는다
  await page.waitForTimeout(800)
  await page.getByRole('button', { name: '요약', exact: true }).click()
  await page.getByRole('button', { name: '키워드', exact: true }).click()
  await page.waitForTimeout(800)
  assert.equal(await page.evaluate(() => document.querySelector('.keywords .pane-body').scrollTop), 0)
  assert.deepEqual(errors, [])
  console.log('PASS: 블록 클릭 → 키워드 탭 → 원문 스크롤, 파란 세로선 제거, 같은 블록 재선택·Enter 이동, 탭 재진입 시 재이동 없음, 클릭 후 마우스를 치우면 강조 해제')
} finally { await browser.close() }
