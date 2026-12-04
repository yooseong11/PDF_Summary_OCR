// API를 대체해 파일 검증·업로드·실패 후 재시도를 검증한다.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
import path from 'node:path'
const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH ?? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', headless: true })
try {
  const page = await browser.newPage()
  const errors = []
  page.on('pageerror', e => { errors.push(String(e)); console.error(String(e)) })
  let uploads = 0
  let jobCreated = false
  let failUpload = true
  const summary = { mode: 'default', overview: '업로드 회귀 검증 결과', key_points: [], conclusion: '' }
  await page.route('**/api/**', async route => {
    const req = route.request(), url = new URL(req.url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    let body
    if (url.pathname === '/api/config') body = { allowed_exts: ['.pdf'], max_upload_mb: 20, ai: { mode: 'fake', ocr: [], llm: {}, embedding: null } }
    else if (url.pathname === '/api/documents' && req.method() === 'POST') {
      uploads++
      assert.equal(url.searchParams.get('stream'), '1')
      if (failUpload) return route.fulfill({ status: 502, contentType: 'application/json', body: JSON.stringify({ error: { message: '업로드 실패' } }) })
      return route.fulfill({ contentType: 'application/x-ndjson', body: JSON.stringify({ step: 'extracting', page: 1, pages: 1 }) + '\n' + JSON.stringify({ done: true, result: { document_id: 8, file_name: 'ko_report.pdf', page_count: 1, ocr_used: false, ocr_pages: [], extract_s: 0 } }) + '\n' })
    } else if (url.pathname.startsWith('/api/jobs')) {
      const job = { job_id: 'test-upload', document_id: 8, file_name: 'ko_report.pdf', mode: 'default', status: 'done', result: { summary }, created_at: 0 }
      if (req.method() === 'POST') jobCreated = true
      body = url.pathname === '/api/jobs' && req.method() === 'GET' ? { items: jobCreated ? [job] : [], total_active: 0 } : job
    }
    else if (url.pathname.endsWith('/active-job')) body = null
    else if (url.pathname === '/api/documents/8') body = { document_id: 8, file_name: 'ko_report.pdf', file_size: 100, file_type: 'pdf', page_count: 1, pages: [], summary, keywords: [], modes: ['default'] }
    else body = { items: [], total: 0, page: 1, page_size: 10 }
    await route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) })
  })
  await page.goto(process.env.APP_URL ?? 'http://localhost:3000')
  await page.getByText('가짜 AI 모드', { exact: true }).waitFor()
  const input = page.locator('input[type=file]').first()
  await input.setInputFiles({ name: 'invalid.exe', mimeType: 'application/octet-stream', buffer: Buffer.from('invalid') })
  await page.getByRole('alert').waitFor()
  assert.equal(uploads, 0)
  await input.setInputFiles(path.resolve(import.meta.dirname, '../../bench/samples/ko_report.pdf'))
  await page.getByRole('button', { name: '시작하기', exact: true }).click()
  await page.getByRole('button', { name: /다시 시도/ }).click()
  // 실패 후 재업로드한 첫 재시도까지 확인하고 다음 재시도는 성공시킨다.
  await page.getByRole('button', { name: /다시 시도/ }).waitFor()
  failUpload = false
  await page.getByRole('button', { name: /다시 시도/ }).click()
  await page.getByText(summary.overview, { exact: true }).waitFor()
  await page.waitForURL('**/documents/8?mode=default')
  assert.equal(uploads, 3)
  assert.deepEqual(errors, [])
  console.log('PASS: 파일 검증, 업로드 실패·재시도, NDJSON 추출 진행, 요약 결과와 상세 URL 연결')
} finally { await browser.close() }
