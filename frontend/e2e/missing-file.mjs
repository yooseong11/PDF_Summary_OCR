// 실행: node e2e/missing-file.mjs (프론트 dev 서버 필요, API는 모두 모킹)
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH ?? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', headless: true })
try {
  const page = await browser.newPage()
  let fileStatus = 404
  let releaseDetail
  const detailGate = new Promise((resolve) => { releaseDetail = resolve })
  const summaryRequests = []
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    if (url.pathname.endsWith('/summary')) summaryRequests.push(url.pathname)
    if (url.pathname === '/api/documents/2') await detailGate
    let body
    if (url.pathname === '/api/config') body = { ai: { mode: 'fake', ocr: [], llm: {}, embedding: null } }
    else if (url.pathname === '/api/jobs') body = { items: [], total_active: 0 }           // 작업 큐 (sud-ws) — 진행 중 없음
    else if (url.pathname.endsWith('/active-job')) body = null
    else if (url.pathname === '/api/documents') body = { items: [1, 2].map((id) => ({ document_id: id, file_name: id === 1 ? 'missing.pdf' : 'next.pdf', created_at: '2026-12-01', keywords: [] })), total: 2, page: 1, page_size: 10 }
    else if (url.pathname.endsWith('/file')) {
      await route.fulfill({ status: fileStatus, contentType: 'application/json', body: JSON.stringify({ error: { code: 'NOT_FOUND', message: '문서를 찾을 수 없습니다.' } }) })
      return
    } else body = { document_id: 1, file_name: 'missing.pdf', file_size: 10, file_type: 'pdf', page_count: 1, created_at: '2026-12-01', text: '', pages: [], summary: { mode: 'sections', overview: '저장된 요약 내용', key_points: [], conclusion: '' }, keywords: [] }
    await route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) })
  })
  await page.goto(process.env.APP_URL ?? 'http://localhost:3000')
  const open = async () => {
    await page.getByRole('link', { name: '문서 목록' }).click()
    await page.getByText('missing.pdf', { exact: true }).click()
  }
  await open()
  await page.waitForURL('**/documents/1?mode=sections')
  await page.reload()
  await page.getByRole('alert').filter({ hasText: '원본 파일을 찾을 수 없습니다' }).waitFor()
  assert.equal(await page.getByText('저장된 요약 내용', { exact: true }).count(), 1)
  await page.getByRole('link', { name: '문서 목록' }).click()
  await page.goBack()
  await page.getByText('저장된 요약 내용', { exact: true }).waitFor()
  await page.goForward()
  await page.waitForURL('**/documents')
  await page.getByText('next.pdf', { exact: true }).click()
  await page.getByRole('status').filter({ hasText: '문서 불러오는 중' }).waitFor()
  assert.equal(await page.getByRole('button', { name: '시작하기', exact: true }).isDisabled(), true)
  assert.deepEqual(summaryRequests, [])
  // 로딩 도중 홈으로 돌아가면 늦게 도착한 상세 응답도 무시한다.
  await page.getByRole('button', { name: 'Dr.Doc 똑똑' }).click()
  const lateDetail = page.waitForResponse((res) => new URL(res.url()).pathname === '/api/documents/2')
  releaseDetail()
  await lateDetail
  await page.waitForTimeout(100)
  assert.equal(await page.getByText('저장된 요약 내용', { exact: true }).count(), 0)
  await page.goto((process.env.APP_URL ?? 'http://localhost:3000') + '/not-found')
  await page.getByRole('heading', { name: '페이지를 찾을 수 없습니다' }).waitFor()
  await page.getByRole('link', { name: '요약하기로 돌아가기' }).click()
  fileStatus = 500
  await open()
  await page.getByRole('alert').filter({ hasText: '원본 파일을 불러오지 못했습니다' }).waitFor()
  await page.getByRole('button', { name: '새 문서 요약' }).click()
  assert.equal(await page.getByRole('alert').count(), 0)
  console.log('PASS: 상세 URL 새로고침·뒤로/앞으로 이동·없는 주소, 파일 누락 404, 일반 실패 500, 저장된 요약 유지, 상세 로딩 중 제출 차단, 홈 이동 후 늦은 응답 무시, 새 문서 오류 초기화')
} finally {
  await browser.close()
}
