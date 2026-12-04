-- Dr.Doc(똑똑) 물리 스키마 기준선 (001) — PostgreSQL 16 + pgvector + pg_trgm
-- 근거: deliverables/200_분석설계/260. ERD (물리 ERD 다이어그램) 3장 컬럼 정의
--
-- 이 파일은 마이그레이션 도입(v0.29) 전까지의 schema.sql 을 그대로 옮긴 것이다. 아래 스크립트는 여러 번 실행해도 안전해서
-- (IF NOT EXISTS, 조건부 DO 블록) 새 DB 는 이 파일로 현재 스키마가 되고, 버전 기록이 없는 기존 DB(v0.05~v0.28 에서 만든 것)도
-- 이 파일로 현재 스키마가 된다.
-- 적용된 뒤에는 고치지 않는다 — 체크섬이 바뀌면 백엔드가 시작을 거부한다. 스키마를 바꾸려면 002_이름.sql 을 새로 추가한다
-- (새 파일은 한 번만 실행되므로 IF NOT EXISTS·DO 블록 없이 그냥 쓰면 된다).

CREATE EXTENSION IF NOT EXISTS vector;     -- 임베딩 벡터·코사인 거리 (IF-06)
CREATE EXTENSION IF NOT EXISTS pg_trgm;    -- ILIKE '%검색어%' 인덱스 (IF-03)

-- 3.1 documents: 업로드 1건 (IF-01)
CREATE TABLE IF NOT EXISTS documents (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file_name   VARCHAR(255) NOT NULL,
    stored_path TEXT         NOT NULL UNIQUE,                 -- data/uploads/{uuid}.{확장자}
    file_size   INTEGER      NOT NULL CHECK (file_size > 0),
    file_type   VARCHAR(10)  NOT NULL CHECK (file_type IN ('pdf', 'image', 'hwp', 'office')),   -- hwp = .hwp/.hwpx, office = docx/xlsx/pptx (PDF 로 변환해 처리)
    page_count  INTEGER      NOT NULL CHECK (page_count > 0),
    ocr_used    BOOLEAN      NOT NULL DEFAULT FALSE,
    ocr_model   VARCHAR(100),
    extract_s   NUMERIC(8,2),
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_documents_created_at ON documents (created_at DESC);

-- 변경 이력 반영 (이미 만든 DB 용 — CREATE TABLE IF NOT EXISTS 는 기존 테이블을 바꾸지 않는다)
-- v0.09: file_type 에 'hwp' 허용. 제약에 'hwp' 가 없을 때만 교체하므로 다시 실행해도 아무 일 없음.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'documents'::regclass AND conname = 'documents_file_type_check'
                     AND pg_get_constraintdef(oid) LIKE '%hwp%') THEN
        ALTER TABLE documents DROP CONSTRAINT IF EXISTS documents_file_type_check;
        ALTER TABLE documents ADD CONSTRAINT documents_file_type_check CHECK (file_type IN ('pdf', 'image', 'hwp'));
    END IF;
END $$;
-- Office: file_type 에 'office' 허용 (위와 같은 패턴).
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'documents'::regclass AND conname = 'documents_file_type_check'
                     AND pg_get_constraintdef(oid) LIKE '%office%') THEN
        ALTER TABLE documents DROP CONSTRAINT IF EXISTS documents_file_type_check;
        ALTER TABLE documents ADD CONSTRAINT documents_file_type_check
            CHECK (file_type IN ('pdf', 'image', 'hwp', 'office'));
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS ix_documents_file_name_trgm ON documents USING gin (file_name gin_trgm_ops);
-- v0.26: 유사 검색 색인 결과 (화면에 드러내기). NULL = 아직 시도 안 함. 화면의 상태는 '현재 임베딩 모델의 청크가 있는가' 와 함께 판단
ALTER TABLE documents ADD COLUMN IF NOT EXISTS index_status VARCHAR(10)
    CHECK (index_status IN ('pending', 'ok', 'failed'));
ALTER TABLE documents ADD COLUMN IF NOT EXISTS index_error VARCHAR(300);     -- 실패 이유 (화면용 짧은 문장, 자세한 건 로그)
ALTER TABLE documents ADD COLUMN IF NOT EXISTS indexed_at TIMESTAMPTZ;

-- 3.2 pages: 페이지 원문 (FR-03·04)
CREATE TABLE IF NOT EXISTS pages (
    document_id BIGINT      NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    page_no     INTEGER     NOT NULL CHECK (page_no >= 1),
    text        TEXT        NOT NULL,
    source      VARCHAR(10) NOT NULL CHECK (source IN ('text_layer', 'ocr')),
    blocks      JSONB,                                          -- 쪽 블록 [{type, text, bbox, rescued}] (화면 표시용, 없으면 NULL)
    PRIMARY KEY (document_id, page_no)
);
-- v0.14: 이전 DB 에 blocks 열 추가 (이미 있으면 무동작)
ALTER TABLE pages ADD COLUMN IF NOT EXISTS blocks JSONB;

-- 3.3 summaries: 요약 (FR-06·07) — 문서·요약 방식마다 1건 (v0.22: 기본·구간별을 따로 보관, 같은 방식으로 다시 요약하면 그 방식만 덮어씀)
CREATE TABLE IF NOT EXISTS summaries (
    document_id BIGINT       NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    mode        VARCHAR(10)  NOT NULL DEFAULT 'default' CHECK (mode IN ('default', 'sections')),
    overview    TEXT         NOT NULL,
    key_points  JSONB        NOT NULL CHECK (jsonb_typeof(key_points) = 'array'),
    conclusion  TEXT         NOT NULL,
    llm         VARCHAR(10)  NOT NULL CHECK (llm IN ('local', 'openai')),   -- 새 요약은 local 만 (openai 는 v0.15 이전 저장분 호환)
    llm_model   VARCHAR(100) NOT NULL,
    elapsed_s   NUMERIC(8,2),
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),
    PRIMARY KEY (document_id, mode)
);

-- v0.15: 요약 방식(기본/구간별)과 구간별 요약 (이미 있으면 무동작)
ALTER TABLE summaries ADD COLUMN IF NOT EXISTS mode VARCHAR(10) NOT NULL DEFAULT 'default'
    CHECK (mode IN ('default', 'sections'));
ALTER TABLE summaries ADD COLUMN IF NOT EXISTS sections JSONB NOT NULL DEFAULT '[]'
    CHECK (jsonb_typeof(sections) = 'array');               -- [{title, page_from, page_to, summary, key_points[]}]

-- 3.4 keywords: 키워드 (FR-05·08) — 요약 결과(문서·방식)마다, idx 는 화면 표시 순서
CREATE TABLE IF NOT EXISTS keywords (
    document_id BIGINT       NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    mode        VARCHAR(10)  NOT NULL DEFAULT 'default' CHECK (mode IN ('default', 'sections')),
    idx         SMALLINT     NOT NULL CHECK (idx >= 0),
    word        VARCHAR(100) NOT NULL,
    category    VARCHAR(50)  NOT NULL,
    pages       INTEGER[]    NOT NULL DEFAULT '{}',          -- 백엔드가 원문에서 찾은 등장 쪽
    PRIMARY KEY (document_id, mode, idx)
);
-- v0.22: 이전 DB(문서당 요약 1건)를 방식별 보관으로 바꿈. 기존 키워드는 그 문서 요약의 방식으로 붙인다.
--        summaries 의 기본키가 아직 (document_id) 일 때만 실행되므로 다시 실행해도 아무 일 없음.
ALTER TABLE keywords ADD COLUMN IF NOT EXISTS mode VARCHAR(10) NOT NULL DEFAULT 'default'
    CHECK (mode IN ('default', 'sections'));
DO $$
DECLARE
    pk_s TEXT;
    pk_k TEXT;
BEGIN
    SELECT conname INTO pk_s FROM pg_constraint
     WHERE conrelid = 'summaries'::regclass AND contype = 'p' AND pg_get_constraintdef(oid) = 'PRIMARY KEY (document_id)';
    IF pk_s IS NOT NULL THEN
        UPDATE keywords k SET mode = s.mode FROM summaries s WHERE s.document_id = k.document_id;
        EXECUTE format('ALTER TABLE summaries DROP CONSTRAINT %I', pk_s);
        ALTER TABLE summaries ADD PRIMARY KEY (document_id, mode);
    END IF;
    SELECT conname INTO pk_k FROM pg_constraint
     WHERE conrelid = 'keywords'::regclass AND contype = 'p' AND pg_get_constraintdef(oid) = 'PRIMARY KEY (document_id, idx)';
    IF pk_k IS NOT NULL THEN
        EXECUTE format('ALTER TABLE keywords DROP CONSTRAINT %I', pk_k);
        ALTER TABLE keywords ADD PRIMARY KEY (document_id, mode, idx);
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS ix_keywords_word_trgm ON keywords USING gin (word gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_keywords_category_trgm ON keywords USING gin (category gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_keywords_pages ON keywords USING gin (pages);

-- 3.5 chunks: 검색 청크·임베딩 (FR-14) — bge-m3 1,024차원
CREATE TABLE IF NOT EXISTS chunks (
    document_id BIGINT       NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    idx         INTEGER      NOT NULL CHECK (idx >= 0),
    page_no     INTEGER      NOT NULL,
    text        TEXT         NOT NULL,
    model       VARCHAR(100) NOT NULL,                        -- 검색은 현재 설정 모델과 같은 행만 사용
    embedding   VECTOR(1024) NOT NULL,
    PRIMARY KEY (document_id, idx)
);
CREATE INDEX IF NOT EXISTS ix_chunks_model ON chunks (model);
CREATE INDEX IF NOT EXISTS ix_chunks_embedding_hnsw ON chunks USING hnsw (embedding vector_cosine_ops);
