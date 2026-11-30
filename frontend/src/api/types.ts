// 백엔드 API 응답 형식 (요구사항 정의서 IF-01 ~ IF-06, backend/app/schemas.py 와 맞춘다)

export type LlmChoice = 'local' | 'openai'

export interface UploadResponse {            // IF-01
  document_id: number
  file_name: string
  page_count: number
  ocr_used: boolean
  ocr_pages: number[]
  extract_s: number
}

export interface KeyPoint { title: string; description: string }
export interface Summary { overview: string; key_points: KeyPoint[]; conclusion: string }
export interface Keyword { word: string; category: string; pages: number[] }

export interface SummaryResponse {           // IF-02
  document_id: number
  summary: Summary
  keywords: Keyword[]
  llm: string
  llm_model: string
  elapsed_s: number
}

export interface PageText { page_no: number; text: string; source: 'text_layer' | 'ocr' }

export interface DocumentDetail {            // IF-04
  document_id: number
  file_name: string
  file_size: number
  file_type: string            // pdf | image | hwp
  page_count: number
  ocr_used: boolean
  ocr_model: string | null
  created_at: string
  text: string
  pages: PageText[]
  summary: Summary | null
  keywords: Keyword[]
  llm: string | null
  llm_model: string | null
}

export interface ListItem {
  document_id: number
  file_name: string
  created_at: string
  page_count: number
  keywords: string[]
  summarized: boolean
}
export interface ListResponse { items: ListItem[]; total: number; page: number; page_size: number }   // IF-03

export interface SimilarItem { document_id: number; file_name: string; created_at: string; keywords: string[]; score: number }
export interface SimilarResponse { items: SimilarItem[]; indexed_documents: number }                  // IF-06

export interface ModelState { name: string; available: boolean; reason: string | null }
export interface ClientConfig {
  max_upload_mb: number
  allowed_exts: string[]
  ai_timeout_s: number
  page_size: number
  max_pages?: number                                 // 문서당 최대 쪽수 (넘으면 업로드 거절)
  hwp?: { available: boolean; detail: string }      // HWP 변환기(rhwp) 준비 여부
  ai: {
    mode: 'local' | 'fake'
    ocr: ModelState[]
    llm: Record<string, ModelState>
    embedding: ModelState | null
  }
}

export interface ProcessingProgress {
  phase?: 'converting' | 'analyzing' | 'ocr' | 'chunk_summary' | 'final_summary'
  page?: number
  total?: number
  pages?: string
}
