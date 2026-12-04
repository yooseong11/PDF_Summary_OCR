// 화면 정의서 4장 메시지 정의 (MSG-01 ~ 08)
// MSG-01: 요구사항 정의서 FR-01 이 이미지·한글 파일도 받으므로 문구에 함께 적었다 (백엔드 errors.py 와 같은 범위).

export const MSG = {
  'MSG-01': 'PDF·이미지·HWP·Office 파일만 업로드할 수 있습니다.',
  'MSG-02': '파일 크기는 20MB 이하여야 합니다.',
  'MSG-03': '문서에서 텍스트를 읽지 못했습니다. 다른 파일로 시도해 주세요.',
  'MSG-04': '요약에 실패했습니다. 다시 시도하거나 다른 모델을 선택해 주세요.',
  'MSG-05': '서버에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.',
  'MSG-09': '이미 처리 중인 파일입니다. 알약에서 진행 상황을 확인하세요.',
  'MSG-06': '검색 결과가 없습니다.',
  // MSG-07(외부 AI 전송 안내)은 v0.16 ChatGPT 제거로 쓰지 않음
  'MSG-08': '요약이 완료되었습니다.',
} as const

export type MsgId = keyof typeof MSG

export function sizeLimitMessage(maxMb: number): string {
  return `파일 크기는 ${maxMb}MB 이하여야 합니다.`
}

export const HWP_UNAVAILABLE = 'HWP 변환기가 설치되지 않아 한글 파일을 처리할 수 없습니다. 관리자에게 문의하세요 (README \'HWP 변환기\').'
export const OFFICE_UNAVAILABLE = 'Office 변환기(LibreOffice)가 설치되지 않아 Word·Excel·PowerPoint 파일을 처리할 수 없습니다. 서버 시작 시 자동 설치되니 잠시 후 다시 시도하세요.'

/** 요약 방식 표시 이름 (목록·결과 화면) */
export const MODE_LABEL = { default: '기본', sections: '구간별' } as const

/** 목록에서 요약 결과 삭제 확인 문구. 어느 업로드인지(업로드 시각)와, 지운 뒤 그 업로드에 무엇이 남는지 알린다.
 *  같은 파일을 여러 번 올리면 업로드마다 따로라서 '같은 이름의 다른 업로드' 는 영향이 없다고 함께 적는다 (v0.22 사용자 보고) */
export function deleteConfirm(name: string, mode: keyof typeof MODE_LABEL | null | undefined,
  uploaded: string, docModes: (keyof typeof MODE_LABEL)[]): string {
  const which = `'${name}' (${uploaded} 업로드)`
  const others = '같은 이름의 다른 업로드에는 영향이 없습니다.'
  if (!mode) return `${which} 문서를 삭제할까요? (요약 전)\n업로드한 파일과 추출한 원문이 지워지며 되돌릴 수 없습니다.\n${others}`
  const head = `${which} 의 ${MODE_LABEL[mode]} 요약 결과를 삭제할까요?`
  const left = docModes.filter((m) => m !== mode)
  return left.length
    ? `${head}\n이 업로드에 ${left.map((m) => `'${MODE_LABEL[m]}'`).join('·')} 결과가 남으므로 업로드한 파일과 원문은 그대로 둡니다.`
    : `${head}\n이 업로드의 마지막 요약 결과라서 업로드한 파일(변환 PDF 포함)과 추출한 원문도 함께 지워집니다. 되돌릴 수 없습니다.\n${others}`
}

/** 목록의 유사 검색 색인 표시 (v0.26) — ok·요약 전은 표시 없음 */
export const INDEX_TAG = {
  failed: { label: '유사 검색 제외', title: (err?: string | null) => `유사 문서 검색에서 빠져 있습니다 — ${err || '색인 실패'}. 문서를 열어 '다시 색인' 을 누르면 다시 시도합니다.` },
  missing: { label: '색인 없음', title: () => "유사 문서 검색용 색인이 없습니다 (예전에 실패했거나 임베딩 모델이 바뀜). 문서를 열어 '다시 색인' 을 누르세요." },
  pending: { label: '색인 중', title: () => '유사 문서 검색용 색인을 만드는 중입니다.' },
} as const

/** 유사 검색 결과 아래 안내: 요약된 문서 중 일부가 검색 대상에서 빠졌으면 알린다 */
export function similarCoverageNote(summarized: number, indexed: number, failed: number): string | null {
  if (summarized === 0 || indexed >= summarized) return null
  const missing = summarized - indexed
  const why = failed > 0 ? `색인 실패 ${failed}건${missing > failed ? `, 색인 없음·진행 중 ${missing - failed}건` : ''}` : `색인 없음·진행 중 ${missing}건`
  return `요약된 문서 ${summarized}건 중 ${indexed}건만 유사 검색 대상입니다 (${why}). 문서 목록에서 문서를 열어 '다시 색인' 을 누르면 다시 시도합니다.`
}

/** 질문하기: 공용 MSG-04 는 '요약 실패' 문구라 질문에는 맞지 않아 따로 둔다 */
export const ASK_FAILED = '답변을 만들지 못했습니다. 잠시 후 다시 시도해 주세요.'
export const ASK_PARTIAL_LABEL = '일부만 참고'
