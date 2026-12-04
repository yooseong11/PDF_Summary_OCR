// 화면 흐름 스모크 테스트 (설치된 Chrome 을 헤드리스로 사용, 모델 불필요)
// 준비: 백엔드를 가짜 AI 모드로 실행 (PDFBRIEF_FAKE_AI=1) + 프론트 dev 서버(3000)
// 실행: node e2e/smoke.mjs [스크린샷 폴더]
import { chromium } from 'playwright-core'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

const BASE = process.env.APP_URL ?? 'http://localhost:3000'
const OUT = process.argv[2] ?? path.join(os.tmpdir(), 'pdfbrief-e2e')
const SAMPLES = path.resolve(import.meta.dirname, '../../bench/samples')
const CHROME = process.env.CHROME_PATH ?? {
  darwin: '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  win32: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
}[process.platform] ?? '/usr/bin/google-chrome'

fs.mkdirSync(OUT, { recursive: true })
const results = []
let imageOcrField = null
let streamUsed = false
const UPLOAD_URL = /\/api\/documents(\?[^/]*)?$/      // IF-01 (진행 스트리밍이면 ?stream=1)
const check = (name, ok, extra = '') => { results.push({ name, ok }); console.log(`${ok ? '✓' : '✗'} ${name}${extra ? ` — ${extra}` : ''}`) }
const shot = (page, name) => page.screenshot({ path: path.join(OUT, `${name}.png`), fullPage: false })

const browser = await chromium.launch({ executablePath: CHROME, headless: true })
const page = await browser.newPage({ viewport: { width: 1400, height: 900 }, acceptDownloads: true })
const consoleErrors = []
// 테스트가 일부러 만든 502(요약 실패)는 제외
page.on('console', (m) => m.type() === 'error' && !m.text().includes('502') && consoleErrors.push(m.text()))
page.on('pageerror', (e) => consoleErrors.push(String(e)))

// 안전장치: 가짜 AI 모드 백엔드에만 실행한다. 다른 서버(실제 모델·운영 DB)가 그 포트에 떠 있으면 그대로 중단.
const cfgRes = await fetch(`${BASE}/api/config`).then((r) => r.json()).catch(() => null)
if (cfgRes?.ai?.mode !== 'fake') {
  console.error(`✗ 중단: ${BASE} 의 백엔드가 가짜 AI 모드가 아닙니다 (mode=${cfgRes?.ai?.mode ?? '응답 없음'}).`
    + ' 실제 모델과 운영 DB 를 쓰지 않도록, PDFBRIEF_FAKE_AI=1 과 테스트 DB 로 띄운 백엔드에서만 실행하세요.')
  await browser.close()
  process.exit(2)
}

try {
  await page.goto(BASE)
  await page.getByRole('button', { name: 'Dr.Doc 똑똑' }).waitFor()
  await shot(page, '01-initial')
  check('SCR-01 진입: 큰 놓기 영역 + 시작 버튼 없음',
    await page.getByText('클릭 & 드래그 드랍 하여 시작하기').isVisible()
    && (await page.getByRole('button', { name: '시작하기', exact: true }).count()) === 0)

  // MSG-01: 허용되지 않은 형식
  const input = page.locator('input[type=file]')
  await input.setInputFiles({ name: 'memo.txt', mimeType: 'text/plain', buffer: Buffer.from('x') })
  check('MSG-01 형식 오류', await page.getByText('PDF·이미지·HWP·Office 파일만').isVisible())

  // Office: 서버에 변환기(LibreOffice)가 없으면 고를 때 바로 안내 (있으면 통과로 둔다)
  await input.setInputFiles({ name: 'memo.docx', mimeType: 'application/octet-stream', buffer: Buffer.from('x') })
  const officeOk = cfgRes.office?.available === true
  check('Office 변환기 없음 안내', officeOk || await page.getByText('Office 변환기(LibreOffice)가 설치되지 않아').isVisible(),
    officeOk ? '변환기 있음 — 건너뜀' : '')

  // 정상 PDF 선택 → 파일 행·토글·시작하기 (미리보기·결과는 시작 전까지 숨김)
  const [chooser] = await Promise.all([
    page.waitForEvent('filechooser'),
    page.getByText('클릭 & 드래그 드랍 하여 시작하기').click(),
  ])
  await chooser.setFiles(path.join(SAMPLES, 'ko_report.pdf'))
  check('파일 첨부: 미리보기·결과 숨김', (await page.locator('.workspace').count()) === 0)
  check('파일 첨부: 파일 행·토글·시작하기',
    (await page.locator('.file-info .file-name').innerText()) === 'ko_report.pdf'
    && (await page.locator('.seg label').count()) === 2
    && await page.getByRole('button', { name: '시작하기', exact: true }).isEnabled())
  await shot(page, '02-selected')

  // v0.16: 요약 모델 선택(ChatGPT)·'그림 속 글자도 읽기' 선택은 화면에서 없앰 — 로컬 모델만, 그림 읽기는 서버 기본값(켬)
  check('모델 선택(ChatGPT) 없음', (await page.getByLabel('ChatGPT').count()) === 0 && (await page.getByText('ChatGPT').count()) === 0)
  check('그림 속 글자 읽기 체크박스 없음', (await page.getByLabel(/그림 속 글자도 읽기/).count()) === 0)
  page.on('request', (req) => {
    if (UPLOAD_URL.test(req.url()) && req.method() === 'POST' && imageOcrField === null) {
      imageOcrField = (req.postData() ?? '').includes('name="image_ocr"')
      streamUsed = req.url().includes('stream=1')
    }
  })

  // 요약 실패 2회(첫 제출·새로고침 후 재제출) → 오류 → 다시 시도(요약만 재호출).
  // 미리보기·스플리터·줌 검사는 처리 중에 수행한다 (시작해야 작업 영역이 나타남)
  let summaryCalls = 0, uploadCalls = 0
  await page.route(UPLOAD_URL, (r) => { if (r.request().method() === 'POST') uploadCalls++; r.continue() })
  await page.route('**/api/documents/*/summary', async (route) => {
    summaryCalls++
    if (summaryCalls <= 2) {
      await new Promise((res) => setTimeout(res, 1200))
      return route.fulfill({ status: 502, contentType: 'application/json',
        body: JSON.stringify({ error: { code: 'AI_FAILED', msg_id: 'MSG-04', message: 'x', detail: '테스트용 실패' } }) })
    }
    return route.continue()
  })
  await page.getByRole('button', { name: '시작하기', exact: true }).last().click()
  await page.getByText(/요약 중|업로드 중|텍스트 추출 중|텍스트 읽는 중|글자 인식|그림·표 읽는 중/).first().waitFor()
  await shot(page, '03-processing')
  check('SCR-02 처리 중 입력 잠금', await page.getByRole('button', { name: '시작하기', exact: true }).isDisabled())
  await page.locator('.preview-main .preview-big').waitFor({ timeout: 20000 })
  await page.waitForRequest('**/api/documents/*/summary', { timeout: 120000 })
  await page.locator('.thumb').nth(1).waitFor({ timeout: 15000 })
  check('FR-02 미리보기 썸네일 2쪽', (await page.locator('.thumb').count()) === 2)
  await page.locator('.thumb').nth(1).click()
  check('썸네일 클릭 → 페이지 이동', await page.getByText('2 / 2').isVisible())
  const stripBox = await page.locator('.preview-card .thumbs').boundingBox()
  const mainBox = await page.locator('.preview-card .preview-main').boundingBox()
  const stripRow = (await page.locator('.thumbs').evaluate((el) => getComputedStyle(el).flexDirection)) === 'row'
  check('썸네일 띠지: 미리보기 카드 안 위쪽 가로 스트립', stripBox && mainBox
    && stripBox.y + stripBox.height <= mainBox.y + 2 && stripRow,
    `${Math.round(stripBox?.width ?? 0)}px`)

  // 미리보기 크기 조절 (Splitter): 오른쪽으로 끌면 커지고, 더블클릭하면 기본 폭
  const card = page.locator('.preview-card')
  const img = page.locator('.preview-main .preview-big')
  const w0 = (await card.boundingBox()).width, i0 = (await img.boundingBox()).width
  const sp = await page.locator('.splitter').boundingBox()
  await page.mouse.move(sp.x + sp.width / 2, sp.y + sp.height / 2)
  await page.mouse.down()
  await page.mouse.move(sp.x + sp.width / 2 + 300, sp.y + sp.height / 2, { steps: 8 })
  await page.mouse.up()
  const w1 = (await card.boundingBox()).width, i1 = (await img.boundingBox()).width
  check('Splitter 오른쪽 드래그 → 미리보기 확대', w1 > w0 + 250 && i1 > i0 + 200, `칸 ${Math.round(w0)}→${Math.round(w1)}px, 페이지 ${Math.round(i0)}→${Math.round(i1)}px`)
  const s1 = (await page.locator('.preview-card .thumbs').boundingBox()).width
  check('띠지: 스플리터와 함께 넓어짐', s1 > w0 * 0.7, `띠지 ${Math.round(s1)}px`)
  await shot(page, '02b-splitter-wide')
  await page.reload()
  await page.getByText('클릭 & 드래그 드랍 하여 시작하기').waitFor()
  await input.setInputFiles(path.join(SAMPLES, 'ko_report.pdf'))
  await page.getByRole('button', { name: '시작하기', exact: true }).last().click()
  await page.locator('.preview-main .preview-big').waitFor({ timeout: 20000 })
  check('새로고침 후에도 폭 유지', Math.abs((await card.boundingBox()).width - w1) < 4)
  await page.locator('.splitter').dblclick()
  check('더블클릭 → 기본 폭(화면 폭의 30%)', Math.abs((await card.boundingBox()).width - w0) < 4, `${Math.round(w0)}px`)
  await page.locator('.splitter').focus()
  await page.keyboard.press('ArrowRight')
  check('키보드 → 로 조절', Math.abs((await card.boundingBox()).width - (w0 + 40)) < 4)
  await page.locator('.splitter').dblclick()                    // 다시 자동 폭 (저장값 지움)

  // +돋보기 → 확대 팝업
  await page.locator('.zoom-btn').click()
  await page.locator('.modal img').waitFor()
  check('돋보기 → 확대 팝업', await page.getByRole('dialog').isVisible())
  const m0 = (await page.locator('.modal img').boundingBox()).width
  await page.keyboard.press('+')
  await page.waitForTimeout(100)
  check('팝업 확대(+)', (await page.locator('.modal img').boundingBox()).width > m0 * 1.2)
  const firstSrc = await page.locator('.modal img').getAttribute('src')
  await page.getByTitle('다음 페이지 (→)').click()
  await page.locator('.modal img').waitFor()
  check('팝업 페이지 이동 (그림도 2쪽으로)', await page.locator('.modal-tools').getByText('2 / 2').isVisible()
    && (await page.locator('.modal img').getAttribute('src')) !== firstSrc)
  await shot(page, '02c-zoom-modal')
  await page.keyboard.press('Escape')
  check('Esc → 팝업 닫힘', (await page.getByRole('dialog').count()) === 0)
  await page.getByText('요약에 실패했습니다').waitFor()
  await page.getByText('요약에 실패했습니다').waitFor()
  await shot(page, '04-error')
  check('MSG-04 + 다시 시도 버튼', await page.getByRole('button', { name: '다시 시도' }).isVisible())
  // 실패 후 '시작하기'를 눌러도 업로드는 다시 하지 않는다 (모델을 바꿔 재시도하는 경우)
  await page.getByRole('button', { name: '시작하기', exact: true }).last().click()
  await page.getByText('개요', { exact: true }).waitFor()
  check('업로드에 image_ocr 를 보내지 않음 (서버 기본값 켬)', imageOcrField === false)
  check('업로드는 진행 스트리밍(?stream=1)', streamUsed)
  check('다시 시도는 요약(IF-02)만 재호출', uploadCalls === 1 && summaryCalls === 2, `upload=${uploadCalls} summary=${summaryCalls}`)
  check('MSG-08 완료 안내', await page.getByText('요약이 완료되었습니다').isVisible())
  await page.waitForTimeout(300)
  await shot(page, '05-summary')
  check('SCR-03 문서 정보 한 줄', await page.locator('.doc-info').innerText().then((t) => t.includes('2쪽') && t.includes('텍스트 추출')))
  check('미리보기 블록 겹쳐 보기', (await page.locator('.block-box').count()) > 0)
  await page.getByLabel('블록 표시').uncheck()
  check('블록 표시 끄기', (await page.locator('.block-box').count()) === 0)
  await page.getByLabel('블록 표시').check()

  // 다운로드 (IF-05)
  const [dl] = await Promise.all([page.waitForEvent('download'), page.getByRole('button', { name: '.txt 다운로드' }).click()])
  check('.txt 파일명 원본명_summary.txt', dl.suggestedFilename() === 'ko_report_summary.txt', dl.suggestedFilename())
  const [dl2] = await Promise.all([page.waitForEvent('download'), page.getByRole('button', { name: '.pdf 다운로드' }).click()])
  check('.pdf 다운로드', dl2.suggestedFilename() === 'ko_report_summary.pdf')

  // SCR-04 키워드
  await page.locator('.result-tabs').getByRole('button', { name: '키워드' }).click()
  await page.locator('.chip').first().waitFor()
  await shot(page, '06-keywords')
  check('SCR-04 칩·범례·하이라이트', (await page.locator('.chip').count()) > 0 && (await page.locator('.legend span').count()) > 0
    && (await page.locator('.pane-body mark.kw').count()) > 0)
  await page.locator('.chip').first().click()
  check('칩 필터: 다른 키워드 흐리게', (await page.locator('mark.kw.dim').count()) > 0)
  await page.locator('.chip').first().click()
  check('요약문 키워드 번호 표식', (await page.locator('.kw-no').count()) > 0)
  check('원문에 키워드 첫 위치 id', (await page.locator('[id^=orig-kw-]').count()) > 0)
  check('원문 블록 종류 표시 (제목·본문…)', (await page.locator('.pane-body .badge.block-type').count()) > 0)
  await page.locator('.kw-no').last().click()
  await page.waitForTimeout(200)
  check('번호 클릭 → 원문 위치 강조', (await page.locator('mark.flash').count()) === 1)
  await shot(page, '07-jump')

  // 키워드 화면에서 확대 팝업 → 원문·요약문이 팝업 위로 겹치지 않아야 함 (팝업은 body 포털)
  await page.locator('.zoom-btn').click()
  await page.locator('.modal img').waitFor()
  const paneBox = await page.locator('.pane-body').first().boundingBox()
  const onTop = await page.evaluate(([x, y]) => !!document.elementFromPoint(x, y)?.closest('.modal-backdrop'),
    [paneBox.x + paneBox.width / 2, paneBox.y + 40])
  check('키워드 화면 + 확대 팝업: 원문이 팝업 위로 안 겹침', onTop)
  await shot(page, '07b-zoom-over-keywords')
  await page.keyboard.press('Escape')

  // 결과 영역이 좁아지면: 원문·요약문 1열, 범례가 상자 안, 키워드 칩 두 줄로 접힘
  const sp2 = await page.locator('.splitter').boundingBox()
  await page.mouse.move(sp2.x + 8, sp2.y + 100)
  await page.mouse.down()
  await page.mouse.move(sp2.x + 8 + 600, sp2.y + 100, { steps: 8 })
  await page.mouse.up()
  const cols = await page.locator('.two-col').evaluate((el) => getComputedStyle(el).gridTemplateColumns.split(' ').length)
  const resultBox = await page.locator('.result-card').boundingBox()
  const legend = await page.locator('.legend').boundingBox()
  check('좁은 폭: 원문·요약문 1열', cols === 1, `결과 영역 ${Math.round(resultBox.width)}px`)
  check('좁은 폭: 범례가 결과 상자 안', legend.x + legend.width <= resultBox.x + resultBox.width + 1)
  check('좁은 폭: 키워드 칩 두 줄 이하', (await page.locator('.chips').boundingBox()).height <= 66)
  await shot(page, '07c-narrow-keywords')
  await page.locator('.splitter').dblclick()

  // 넓은 표·긴 문자열이 결과 칸에 들어와도 스플리터 최대 + 페이지 가로 스크롤 없음
  await page.evaluate(() => {
    document.querySelector('.result-card')?.insertAdjacentHTML('beforeend',
      '<table style="width:2000px"><tr>' + '<td>widecell</td>'.repeat(20) + '</tr></table>'
      + '<p>' + 'a'.repeat(500) + '</p>')
  })
  const spw = await page.locator('.splitter').boundingBox()
  await page.mouse.move(spw.x + spw.width / 2, spw.y + 100)
  await page.mouse.down()
  await page.mouse.move(spw.x + spw.width / 2 + 900, spw.y + 100, { steps: 8 })
  await page.mouse.up()
  await page.waitForTimeout(300)
  const docW = await page.evaluate(() => document.documentElement.scrollWidth)
  check('넓은 표 + 스플리터 최대: 페이지 가로 스크롤 없음', docW === 1400, `${docW}px`)

  // 질문하기 탭 (ADR 0006): 짧은 문서는 전문을 근거로 답하고, 근거 쪽 칩을 누르면 미리보기가 그 쪽으로 이동한다
  await page.locator('.result-tabs').getByRole('button', { name: '질문하기' }).click()
  await page.getByLabel('질문 입력').fill('이 문서의 내용을 알려 주세요')
  await page.getByLabel('질문 입력').press('Enter')
  await page.locator('.ask-a .ask-text').first().waitFor()
  await page.locator('.ask-cite').first().waitFor()
  check('질문하기: 질문·답변 표시', (await page.locator('.ask-q').first().innerText()).includes('내용을 알려')
    && (await page.locator('.ask-a .ask-text').first().innerText()).trim().length > 0)
  const citePage = Number((await page.locator('.ask-cite').first().innerText()).replace(/\D/g, ''))
  await page.locator('.ask-cite').first().click()
  check('질문하기: 근거 칩 → 미리보기 쪽 이동', await page.getByText(`${citePage} / 2`).first().isVisible(), `p.${citePage}`)
  await page.locator('.result-tabs').getByRole('button', { name: '요약' }).click()
  await page.locator('.result-tabs').getByRole('button', { name: '질문하기' }).click()
  check('질문하기: 탭을 오가도 대화 유지', (await page.locator('.ask-turn').count()) === 1)
  await shot(page, '07-ask')

  // SCR-05 문서 목록
  await page.locator('.tabs').getByRole('link', { name: '문서 목록' }).click()
  await page.locator('.doc-table tbody tr').first().waitFor()
  await shot(page, '08-list')
  check('SCR-05 목록 최신순', (await page.locator('.doc-table tbody tr').first().innerText()).includes('ko_report.pdf'))
  await page.getByPlaceholder(/문서명 또는 키워드/).fill('없는검색어zz')
  await page.getByRole('button', { name: '검색' }).click()
  await page.getByText('검색 결과가 없습니다').waitFor()
  check('MSG-06 빈 결과', true)
  // (유사 문서 검색은 목록 검색창이 아니라 문서 상세의 '비슷한 문서'에서 한다 — 그쪽은 API 모킹 e2e 로 확인)

  // 저장된 결과 열기 (다시 요약하지 않음)
  const before = summaryCalls
  await page.locator('.doc-table tbody tr').first().click()
  await page.getByText('개요', { exact: true }).waitFor()
  check('목록 → 저장된 요약 열기(재요약 없음)', summaryCalls === before)
  await page.waitForTimeout(800)
  await shot(page, '10-reopened')

  // 오른쪽 가장자리 '‹ 모델' → 사용 중인 모델 목록, '›' 로 닫기
  await page.getByRole('button', { name: '모델 목록 열기' }).click()
  const panel = page.getByRole('complementary', { name: '현재 사용 중인 모델' })
  await panel.waitFor()
  check('모델 목록 패널 열기', (await panel.getByText('사용 중', { exact: true }).count()) >= 3
    && await panel.getByText('OCR', { exact: true }).isVisible())
  await page.waitForTimeout(300)                       // 슬라이드 애니메이션(0.18s) 뒤에 찍기
  await shot(page, '09b-model-panel')
  const tabBox = await page.getByRole('button', { name: '모델 목록 닫기' }).boundingBox()
  const panelBox = await panel.boundingBox()
  check('열린 뒤 같은 탭이 패널 왼쪽에 붙어 › 닫기', Math.abs(tabBox.x + tabBox.width - panelBox.x) <= 2
    && (await page.getByRole('button', { name: '모델 목록 닫기' }).innerText()).includes('닫기'))
  await page.getByRole('button', { name: '모델 목록 닫기' }).click()
  check('모델 목록 패널 닫기', (await panel.count()) === 0 && await page.getByRole('button', { name: '모델 목록 열기' }).isVisible())

  // 제목 클릭 → 홈 (문서 목록에서도, 결과 화면에서도 첫 화면으로)
  await page.locator('.tabs').getByRole('link', { name: '문서 목록' }).click()
  await page.locator('.doc-table').waitFor()
  await page.getByRole('button', { name: 'Dr.Doc 똑똑' }).click()
  check('제목 클릭 → 홈(요약하기 첫 화면)', await page.getByText('클릭 & 드래그 드랍 하여 시작하기').isVisible()
    && (await page.locator('.tabs button.active').innerText()) === '요약하기')

  // 새 문서 요약 → 초기화 (저장된 결과를 다시 열어 확인)
  await page.locator('.tabs').getByRole('link', { name: '문서 목록' }).click()
  await page.locator('.doc-table tbody tr').first().click()
  await page.getByText('개요', { exact: true }).waitFor()
  await page.getByRole('button', { name: '새 문서 요약' }).click()
  check('새 문서 요약 → 초기 상태', await page.getByText('클릭 & 드래그 드랍 하여 시작하기').isVisible())

  // 요약 방식 '구간별' (10쪽 문서): 요청에 mode 가 실리고, 구간별 요약이 쪽 범위와 함께 나온다
  let modeSent = null
  await page.route('**/api/documents/*/summary', (route) => {
    modeSent = route.request().postDataJSON()?.mode ?? null
    return route.continue()
  })
  await page.locator('input[type=file]').setInputFiles(path.resolve(SAMPLES, '../samples_real/arch_10p.pdf'))
  await page.getByLabel('구간별', { exact: true }).check()
  await page.getByRole('button', { name: '시작하기', exact: true }).last().click()
  await page.getByText('개요', { exact: true }).waitFor({ timeout: 60000 })
  check('구간별: 요청에 mode=sections', modeSent === 'sections', String(modeSent))
  const nSections = await page.locator('.section-no').count()
  check('구간별: 번호 2개 이상 + 한 번에 한 구간', nSections >= 2 && (await page.locator('.section-card').count()) === 1, `${nSections}개`)
  const firstTitle = await page.locator('.section-title').innerText()
  const firstPages = await page.locator('.section-card .section-pages').innerText()
  await page.locator('.section-no').nth(1).click()
  check('구간별: 2번 → 다른 구간·쪽 범위', (await page.locator('.section-no.active').innerText()) === '2'
    && (await page.locator('.section-card .section-pages').innerText()) !== firstPages, `${firstTitle} → ${await page.locator('.section-title').innerText()}`)
  await page.getByRole('button', { name: '다음 구간' }).click()
  check('구간별: 다음 › → 3번', (await page.locator('.section-no.active').innerText()) === (nSections >= 3 ? '3' : '2'))
  await shot(page, '12-sections')
  // 넓은 화면: 최대 폭 제한 없이 좌우 여백만 조금
  await page.evaluate(() => localStorage.removeItem('pdfbrief.previewWidth'))   // 직접 조절한 폭이 없을 때 기준
  await page.setViewportSize({ width: 2560, height: 1200 })
  await page.waitForTimeout(300)                                  // ResizeObserver → 다시 그리기
  const appBox = await page.locator('.app').boundingBox()
  check('넓은 화면(2560px): 좌우 여백 30px 이하', appBox.x <= 1 && appBox.width >= 2560 - 2, `x=${appBox.x} w=${appBox.width}`)
  const resBox = await page.locator('.result-card').boundingBox()
  const prevW = (await page.locator('.preview-card').boundingBox()).width
  check('넓은 화면: 미리보기도 화면 폭에 맞춰 커짐', prevW > 600, `${Math.round(prevW)}px`)
  check('넓은 화면: 결과 영역이 오른쪽 끝까지', 2560 - (resBox.x + resBox.width) <= 30, `오른쪽 여백 ${Math.round(2560 - resBox.x - resBox.width)}px`)
  await shot(page, '13-wide')
  await page.setViewportSize({ width: 1400, height: 900 })
  // 결과가 나온 뒤: 같은 방식이면 시작하기 비활성, 방식을 바꾸면 다시 활성 → 업로드 없이 요약만 다시
  const submitBtn = page.getByRole('button', { name: '시작하기', exact: true }).last()
  check('결과 후 같은 방식 → 시작하기 비활성', await submitBtn.isDisabled())
  await page.getByLabel('기본', { exact: true }).check()
  check('결과 후 방식 변경 → 시작하기 활성', await submitBtn.isEnabled())
  const uploadsBefore = uploadCalls
  const [req] = await Promise.all([page.waitForRequest('**/api/documents/*/summary'), submitBtn.click()])
  modeSent = req.postDataJSON()?.mode ?? null
  await page.waitForResponse((r) => r.url().includes('/api/documents/') && r.request().method() === 'GET' && /\/documents\/\d+(\?|$)/.test(r.url()))
  await page.locator('.result-tabs').waitFor()
  check('방식 바꿔 다시 요약: mode=default, 업로드 없음, 구간 요약 사라짐',
    modeSent === 'default' && uploadCalls === uploadsBefore && (await page.getByText('구간별 요약').count()) === 0,
    `mode=${modeSent} upload ${uploadsBefore}→${uploadCalls}`)
  check('다시 요약 후 시작하기 비활성', await submitBtn.isDisabled())

  // v0.22 방식별 보관: 기본·구간별 결과가 둘 다 남고, 저장된 방식으로 바꾸면 다시 요약 없이 그 결과를 본다
  check('저장된 결과 안내: 기본·구간별', (await page.locator('.saved-modes').innerText()).includes('구간별'))
  const callsBeforeSwitch = summaryCalls
  await page.getByLabel('구간별', { exact: true }).check()
  await page.locator('.section-no').first().waitFor()
  check('저장된 구간별로 전환: 다시 요약 없음 + 구간 요약 보임 + 요약하기 비활성',
    summaryCalls === callsBeforeSwitch && await submitBtn.isDisabled(), `summary 호출 ${callsBeforeSwitch}→${summaryCalls}`)

  // 목록: 행 = 요약 결과. 같은 업로드의 결과끼리 묶여 보이고 결과별로 삭제.
  // 같은 파일을 한 번 더 올려 요약해 둔다 (API 로) — 같은 이름의 다른 업로드와 구분되는지까지 본다 (v0.22 사용자 보고 상황)
  const fd = new FormData()
  fd.append('file', new Blob([fs.readFileSync(path.resolve(SAMPLES, '../samples_real/arch_10p.pdf'))]), 'arch_10p.pdf')
  const other = await fetch(`${BASE}/api/documents`, { method: 'POST', body: fd }).then((r) => r.json())
  await fetch(`${BASE}/api/documents/${other.document_id}/summary`, {
    method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ mode: 'default' }) })
  await page.locator('.tabs').getByRole('link', { name: '문서 목록' }).click()
  const searchArch = async () => {
    await page.getByPlaceholder(/문서명 또는 키워드/).fill('arch_10p')
    await page.getByRole('button', { name: '검색' }).click()
    await page.waitForTimeout(300)
    await archRows.first().waitFor()
  }
  const archRows = page.locator('.doc-table tbody tr')
  const rowInfo = async () => Promise.all((await archRows.all()).map(async (r) => ({
    tag: await r.locator('.mode-tag').innerText().catch(() => '-'),
    same: (await r.locator('td.name').innerText()).includes('같은 업로드'),
  })))
  await searchArch()
  const info = await rowInfo()
  // 순서: [다른 업로드 기본(가장 최근)] [방금 문서 기본] [방금 문서 구간별 — 같은 업로드 표시]
  check('목록: 같은 업로드의 기본·구간별은 붙어서(둘째는 같은 업로드 표시), 같은 이름의 다른 업로드는 따로',
    info.length === 3 && info[0].tag === '기본' && !info[0].same && info[1].tag === '기본' && !info[1].same
      && info[2].tag === '구간별' && info[2].same,
    info.map((x) => `${x.tag}${x.same ? '(같은 업로드)' : ''}`).join(','))
  check('목록: 업로드 시각 표시', /\d\d-\d\d \d\d:\d\d/.test(await archRows.first().locator('td.time').first().innerText()))
  await shot(page, '14-list-modes')
  let dialogMsg = ''
  const deleteRow = async (n) => {
    page.once('dialog', (d) => { dialogMsg = d.message(); d.accept() })
    const [res] = await Promise.all([
      page.waitForResponse((r) => r.request().method() === 'DELETE'),
      archRows.nth(n).getByRole('button', { name: /삭제/ }).click(),
    ])
    await page.waitForTimeout(300)
    return res.json()
  }
  const del1 = await deleteRow(2)                                     // 방금 문서의 구간별 (지금 화면에 열려 있는 결과)
  const after1 = await rowInfo()
  check('구간별 결과 삭제: 이 업로드에 기본이 남는다는 확인 + 파일 유지 + 두 업로드의 기본만 남음',
    dialogMsg.includes("이 업로드에 '기본' 결과가 남으므로") && dialogMsg.includes(' 업로드)') && del1.document_deleted === false
      && after1.length === 2 && after1.every((x) => x.tag === '기본' && !x.same), dialogMsg.split('\n')[0])
  await page.locator('.tabs').getByRole('link', { name: '요약하기' }).click()
  check('보고 있던 결과를 지우면 요약하기 첫 화면으로', await page.getByText('선택된 파일 없음').isVisible())
  await page.locator('.tabs').getByRole('link', { name: '문서 목록' }).click()
  await searchArch()
  const del2 = await deleteRow(1)                                     // 방금 문서의 마지막 결과(기본) — 다른 업로드(0번)는 그대로
  const gone = (await fetch(`${BASE}/api/documents/${del2.document_id}/file`)).status   // 브라우저 밖에서 확인 (콘솔 404 안 남김)
  const rest = await fetch(`${BASE}/api/documents?q=arch_10p`).then((r) => r.json())
  const restFile = rest.items.length === 1 ? (await fetch(`${BASE}/api/documents/${rest.items[0].document_id}/file`)).status : 0
  check('마지막 결과 삭제: 파일까지 지운다는 확인 + 그 업로드 파일 404 + 같은 이름의 다른 업로드 파일은 그대로',
    dialogMsg.includes('업로드한 파일') && dialogMsg.includes('같은 이름의 다른 업로드에는 영향이 없습니다')
      && del2.document_deleted === true && gone === 404 && restFile === 200, `삭제 ${gone} · 남은 업로드 ${restFile}`)
  await page.getByRole('button', { name: 'Dr.Doc 똑똑' }).click()
  // 긴 문서 (LONG_PDF 가 있을 때만): 썸네일 전 쪽, 원문 마지막 쪽까지 (DF-02)
  if (process.env.LONG_PDF) {
    await page.getByRole('button', { name: 'Dr.Doc 똑똑' }).click()
    await page.locator('input[type=file]').setInputFiles(process.env.LONG_PDF)
    await page.locator('.thumb').first().waitFor()
    const n = await page.locator('.thumb').count()
    check('긴 문서: 썸네일이 모든 쪽', n === Number(process.env.LONG_PDF_PAGES ?? n), `${n}장`)
    await page.locator('.thumb').last().scrollIntoViewIfNeeded()
    await page.locator('.thumb').last().locator('img').waitFor({ timeout: 10000 })
    check('긴 문서: 스크롤하면 마지막 썸네일도 그려짐', true)
    await page.getByRole('button', { name: '시작하기', exact: true }).last().click()
    await page.getByText('개요', { exact: true }).waitFor({ timeout: 120000 })
    await page.locator('.result-tabs').getByRole('button', { name: '키워드' }).click()
    const lastLabel = await page.locator('.page-label').last().innerText()
    check('긴 문서: 원문이 마지막 쪽까지', lastLabel.startsWith(`p.${n}`), lastLabel)
  }

  // 한글 문서 (HWP_SAMPLE 이 있을 때만 — 백엔드에 rhwp 또는 가짜 변환기 필요)
  if (process.env.HWP_SAMPLE) {
    await page.getByRole('button', { name: 'Dr.Doc 똑똑' }).click()
    await page.locator('input[type=file]').setInputFiles(process.env.HWP_SAMPLE)
    check('HWP 선택 → 변환 안내 미리보기', await page.getByText('한글 문서는 바로 미리볼 수 없습니다').isVisible())
    await page.getByRole('button', { name: '시작하기', exact: true }).last().click()
    await page.getByText('개요', { exact: true }).waitFor()
    check('HWP 요약 → 문서 정보 "HWP 변환"', (await page.locator('.doc-info').innerText()).includes('HWP 변환'))
    await page.locator('.thumb').first().waitFor({ timeout: 15000 })
    check('HWP 업로드 후 변환 PDF 로 미리보기', (await page.locator('.thumb').count()) > 0)
    await shot(page, '11-hwp-result')
    await page.locator('.tabs').getByRole('link', { name: '문서 목록' }).click()
    await page.locator('.doc-table tbody tr').first().click()
    await page.locator('.thumb').first().waitFor({ timeout: 15000 })
    check('목록에서 연 HWP 문서도 변환 PDF 미리보기', (await page.locator('.thumb').count()) > 0)
  }
} catch (e) {
  check('예외 없이 완료', false, String(e).split('\n')[0])
  await shot(page, 'zz-failure')
} finally {
  check('브라우저 콘솔 오류 없음', consoleErrors.length === 0, consoleErrors.slice(0, 3).join(' | '))
  await browser.close()
}
const failed = results.filter((r) => !r.ok).length
console.log(`\n${results.length - failed}/${results.length} 통과 · 스크린샷: ${OUT}`)
process.exit(failed ? 1 : 0)
