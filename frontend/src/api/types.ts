// 백엔드 API 응답 형식 (요구사항 정의서 IF-01 ~ IF-06, backend/app/schemas.py 와 맞춘다)


export interface UploadResponse {            // IF-01
  document_id: number
  file_name: string
  page_count: number
  ocr_used: boolean
  ocr_pages: number[]
  extract_s: number
}

export interface KeyPoint { title: string; description: string }
/** 요약 방식: default = 전체 요약 1개 (기존) · sections = 내용 구간별 요약 + 전체 요약 */
export type SummaryMode = 'default' | 'sections'
/** 구간별 요약 1개 (쪽 범위는 원문 기준) */
export interface SummarySection { title: string; page_from: number; page_to: number; summary: string; key_points: string[] }
export interface Summary {
  overview: string; key_points: KeyPoint[]; conclusion: string
  mode?: SummaryMode; sections?: SummarySection[]          // 예전 서버 응답에는 없을 수 있음
}
export interface Keyword { word: string; category: string; pages: number[] }

export interface SummaryResponse {           // IF-02
  document_id: number
  summary: Summary
  keywords: Keyword[]
  llm: string
  llm_model: string
  elapsed_s: number
}

/** 쪽 안의 블록 (제목·본문·표·그림…). bbox 는 쪽 기준 0~1000, 표는 마크다운. rescued: 그림 읽기 모델(Surya)이 읽음 */
export interface OcrBlock { type: string; text: string; bbox: number[] | null; rescued?: boolean }

export interface PageText { page_no: number; text: string; source: 'text_layer' | 'ocr'; blocks?: OcrBlock[] | null }

export interface DocumentDetail {            // IF-04
  document_id: number
  file_name: string
  file_size: number
  file_type: string            // pdf | image | hwp | office
  page_count: number
  ocr_used: boolean
  ocr_model: string | null
  created_at: string
  text: string
  pages: PageText[]
  summary: Summary | null      // 요청한 방식의 결과 (없으면 가장 최근 결과)
  modes?: SummaryMode[]        // 이 문서에 저장된 요약 방식들 (v0.22: 기본·구간별을 따로 보관)
  keywords: Keyword[]
  llm: string | null
  llm_model: string | null
  index_status?: IndexStatus | null   // 유사 검색 색인 상태 (문서 단위). null = 요약 전
  index_error?: string | null
}

export interface ListItem {                  // 행 = 요약 결과 (문서 × 요약 방식). 요약 전 문서는 mode=null 한 행
  document_id: number
  file_name: string
  created_at: string            // 업로드 시각
  page_count: number
  keywords: string[]
  summarized: boolean
  mode?: SummaryMode | null
  summarized_at?: string | null // 이 결과를 만든 시각
  result_count?: number         // 이 문서에 저장된 요약 결과 수 (1이면 지울 때 파일까지 지워짐)
  doc_modes?: SummaryMode[]     // 이 문서(업로드)에 저장된 요약 방식들 — 삭제하면 무엇이 남는지 안내
  index_status?: IndexStatus | null   // 유사 검색 색인 상태 (v0.26). null = 요약 전
  index_error?: string | null         // failed 일 때 이유
}
export interface DeleteResponse { document_id: number; mode: SummaryMode | null; document_deleted: boolean }

/** 요약 작업 (비동기 큐). progress: 추출 {stage:'extracting', step, page, pages} ·
 *  요약 {stage:'summarizing', step: 'note'|'section'|'final', page, pages, title?, draft?(생성 중인 최종 요약 JSON)}.
 *  section/sections·part/parts 는 예전(sud-ws v0.25) 형식 */
export type JobStatus = 'uploading' | 'extracting' | 'waiting' | 'extracted' | 'queued' | 'running' | 'done' | 'failed'
export interface JobProgress {
  stage: string; section?: number; sections?: number; title?: string
  step?: string; page?: number; pages?: number; part?: number; parts?: number; draft?: string
}
export interface JobResult { document_id: number; summary: Summary; keywords: Keyword[]; llm: string; llm_model: string; elapsed_s: number }
export interface JobInfo {
  job_id: string; document_id: number | null; file_name: string; mode: SummaryMode; llm: string
  status: JobStatus; progress: JobProgress | null; result: JobResult | null
  error: { code?: string; msg_id?: string | null; message?: string; detail?: string } | null
  created_at: number; started_at: number | null; finished_at: number | null
}
export interface JobListResponse { items: JobInfo[]; total_active: number }
export interface ListResponse { items: ListItem[]; total: number; page: number; page_size: number }   // IF-03

export interface SimilarItem { document_id: number; file_name: string; created_at: string; keywords: string[]; score: number }
export interface SimilarResponse {                                                                   // IF-06
  items: SimilarItem[]; indexed_documents: number
  summarized_documents?: number; failed_documents?: number      // v0.26: 요약됐지만 검색 대상에서 빠진 문서를 알리려고
}
/** 유사 검색 색인 상태: ok · failed(실패, 이유 있음) · pending(색인 중) · missing(요약됐지만 색인 없음 — 예전 실패·모델 변경) */
export type IndexStatus = 'ok' | 'failed' | 'pending' | 'missing'
export interface ReindexResponse { indexed: number; failed: { document_id: number; error: string }[]; model: string }

export interface ModelState { name: string; available: boolean; reason: string | null }
export interface ClientConfig {
  max_upload_mb: number
  allowed_exts: string[]
  ai_timeout_s: number
  page_size: number
  max_pages?: number
  image_ocr_default?: boolean                        // '그림 속 글자도 읽기' 기본값                                 // 문서당 최대 쪽수 (넘으면 업로드 거절)
  hwp?: { available: boolean; detail: string }      // HWP 변환기(rhwp) 준비 여부
  office?: { available: boolean; detail: string }   // Office 변환기(soffice) 준비 여부
  ai: {
    mode: 'local' | 'fake'
    ocr: ModelState[]
    llm: Record<string, ModelState>
    embedding: ModelState | null
    figure?: ModelState | null          // 그래프·인포그래픽 읽기 (비전 모델)
  }
}

/** 문서 질문하기 (POST /documents/{id}/ask) — 대화는 서버에 저장하지 않으므로 이전 턴을 같이 보낸다 */
export interface AskTurn { q: string; a: string }
export interface AskCitation { page_no: number; block_index?: number | null; excerpt: string }   // block_index: 그 쪽 blocks 안의 순서 (원문 블록 이동용)
export interface AskResponse {
  answer: string; citations: AskCitation[]
  mode: 'full' | 'retrieved' | 'partial'      // 전문 / 검색한 조각 / 색인 없이 앞부분만
  note?: string | null; model: string
}
