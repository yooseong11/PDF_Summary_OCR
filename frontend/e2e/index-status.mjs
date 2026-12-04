// v0.26 유사 검색 색인 실패가 화면에 드러나는지: 목록 '유사 검색 제외'·'색인 없음' 표시, '다시 색인', 유사 검색 안내.
// 실행: node e2e/index-status.mjs (프론트 dev 서버 필요, API 는 모두 모킹 — 가짜 AI 는 색인이 실패하지 않으므로)
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH ?? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', headless: true })
try {
  const page = await browser.newPage({ viewport: { width: 1400, height: 900 } })
  const consoleErrors = []
  page.on('pageerror', (e) => consoleErrors.push(String(e)))
  let fixed = false                                            // 다시 색인 후 상태
  const reindexCalls = []
  const row = (id, name, status, error = null) => ({
    document_id: id, file_name: name, created_at: '2026-12-01T16:03:00+09:00', page_count: 50, keywords: ['인구'],
    summarized: true, mode: 'default', summarized_at: '2026-12-01T16:05:00+09:00', result_count: 1, doc_modes: ['default'],
    index_status: status, index_error: error,
  })
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    if (!url.pathname.startsWith('/api/')) return route.continue()      // /src/api/*.ts 소스 모듈은 그대로
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
    if (url.pathname === '/api/config') return json({ ai: { mode: 'fake', ocr: [], llm: {}, embedding: null } })
    if (url.pathname === '/api/jobs') return json({ items: [], total_active: 0 })          // 작업 큐 (sud-ws) — 진행 중 없음
    if (url.pathname.endsWith('/active-job')) return json(null)
    if (url.pathname === '/api/documents') {
      return json({ items: [
        row(8, '인구주택총조사 보도자료.hwpx', fixed ? 'ok' : 'failed', fixed ? null : '문단이 너무 길어 임베딩 모델이 처리하지 못했습니다'),
        row(4, '증권사리포트.pdf', 'missing'),
        row(3, '정상문서.pdf', 'ok'),
      ], total: 3, page: 1, page_size: 10 })
    }
    if (url.pathname === '/api/search/reindex') {
      reindexCalls.push(url.searchParams.get('document_id'))
      fixed = true
      return json({ indexed: 1, failed: [], model: 'bge-m3:Q8_0' })
    }
    if (url.pathname === '/api/search/similar') {
      return json({ items: [{ document_id: 3, file_name: '정상문서.pdf', created_at: '2026-12-01', keywords: [], score: 0.81 }],
        indexed_documents: 30, summarized_documents: 37, failed_documents: 7 })
    }
    return json({})
  })
  await page.goto(process.env.APP_URL ?? 'http://localhost:3000')
  await page.locator('.tabs').getByRole('link', { name: '문서 목록' }).click()

  // 1) 목록: 실패·색인 없음 표시 (정상 문서는 표시 없음), 실패 이유는 마우스를 올리면
  const failedTag = page.locator('.index-tag.failed')
  await failedTag.waitFor()
  assert.equal(await failedTag.innerText(), '유사 검색 제외')
  assert.match(await failedTag.getAttribute('title'), /문단이 너무 길어/)
  assert.equal(await page.locator('.index-tag.missing').innerText(), '색인 없음')
  assert.equal(await page.locator('.index-tag').count(), 2, '정상 문서에는 표시 없음')
  assert.equal(await page.getByRole('button', { name: /다시 색인/ }).count(), 2)

  // 2) '다시 색인' → 그 문서만 요청, 행을 열지 않음, 표시 사라짐 + 안내
  await page.getByRole('button', { name: '인구주택총조사 보도자료.hwpx 다시 색인' }).click()
  await page.getByText("'인구주택총조사 보도자료.hwpx' 을(를) 다시 색인했습니다").waitFor()
  assert.deepEqual(reindexCalls, ['8'])
  assert.equal(await page.locator('.index-tag.failed').count(), 0)
  assert.equal(await page.locator('.tabs').getByRole('link', { name: '문서 목록' }).getAttribute('class'), 'active',
    '다시 색인 버튼을 눌러도 행(결과 열기)이 눌리면 안 됨')

  // 3) 유사 검색: 요약된 37건 중 30건만 대상이라는 안내
  await page.getByText('유사 문서 검색', { exact: true }).click()
  await page.getByPlaceholder(/문장/).fill('인구 조사 결과')
  await page.getByRole('button', { name: '검색' }).click()
  await page.getByText('요약된 문서 37건 중 30건만 유사 검색 대상입니다 (색인 실패 7건)', { exact: false }).waitFor()
  assert.deepEqual(consoleErrors, [])
  console.log("PASS: 목록 '유사 검색 제외'(이유 툴팁)·'색인 없음' 표시, 다시 색인(그 문서만·행 안 열림·표시 사라짐), 유사 검색 37건 중 30건 안내")
} finally {
  await browser.close()
}
