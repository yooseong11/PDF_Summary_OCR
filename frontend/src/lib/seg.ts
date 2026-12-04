export interface SegOption { value: string; label: string; title?: string }

export const SUMMARY_MODE_OPTIONS: [SegOption, SegOption] = [
  { value: 'default', label: '기본', title: '문서 전체를 하나의 요약으로 만듭니다.' },
  {
    value: 'sections', label: '구간별',
    title: '원문의 제목 구조로 내용 구간을 나눠 구간마다 요약하고, 전체 요약도 함께 만듭니다.\n'
      + '짧거나 구조가 없는 문서는 전체 요약만 나옵니다. 기본보다 시간이 더 걸립니다.',
  },
]

/** 결과 화면 탭: 요약 · 원문 · 비슷한 문서 · 질문하기 */
export type ResultTab = 'summary' | 'keywords' | 'similar' | 'ask'
