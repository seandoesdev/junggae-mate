-- 중개메이트 스키마 v0.3 (고객·거래·고객 자료 중심). 기동 시 매번 실행되므로 모두 멱등적이어야 한다.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE IF NOT EXISTS tenants (
  id    SERIAL PRIMARY KEY,
  name  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
  id            SERIAL PRIMARY KEY,
  tenant_id     INT NOT NULL REFERENCES tenants(id),
  email         TEXT NOT NULL UNIQUE,
  name          TEXT NOT NULL,
  role          TEXT NOT NULL CHECK (role IN ('agent', 'admin')),
  password_hash TEXT NOT NULL
);

-- 고객: 사무소 공유. agent_id는 담당 중개사
CREATE TABLE IF NOT EXISTS customers (
  id               SERIAL PRIMARY KEY,
  tenant_id        INT NOT NULL REFERENCES tenants(id),
  agent_id         INT NOT NULL REFERENCES users(id),
  name             TEXT NOT NULL,
  deal_type        TEXT NOT NULL DEFAULT '매수',
  phone            TEXT,
  budget_max       INT,
  area_min         NUMERIC(6,2),
  district         TEXT,
  station_walk_max INT,
  preferences      TEXT[] NOT NULL DEFAULT '{}',
  first_home       BOOLEAN NOT NULL DEFAULT false,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS customers_tenant_idx ON customers (tenant_id);

-- 상담 기록 타임라인 (자동 기록 + 메모)
CREATE TABLE IF NOT EXISTS activities (
  id           SERIAL PRIMARY KEY,
  customer_id  INT NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
  user_id      INT REFERENCES users(id),
  text         TEXT NOT NULL,
  at           TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS activities_customer_idx ON activities (customer_id, at DESC);

-- 매물: 제휴 API / 사무소 DB / 중개사 직접 등록만 허용 (크롤링 금지). agent_id는 담당 중개사
CREATE TABLE IF NOT EXISTS listings (
  id               SERIAL PRIMARY KEY,
  tenant_id        INT NOT NULL REFERENCES tenants(id),
  agent_id         INT REFERENCES users(id),
  label            TEXT,
  title            TEXT NOT NULL,
  complex_name     TEXT NOT NULL,
  address          TEXT NOT NULL,
  district         TEXT NOT NULL,
  price            INT NOT NULL,
  area_m2          NUMERIC(6,2) NOT NULL,
  floor            TEXT,
  station          TEXT,
  station_walk_min INT,
  park_walk_min    INT,
  lat              DOUBLE PRECISION,
  lng              DOUBLE PRECISION,
  description      TEXT,
  source           TEXT NOT NULL,
  source_date      DATE NOT NULL,
  status           TEXT NOT NULL DEFAULT 'active',
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS listings_tenant_idx ON listings (tenant_id, district);

CREATE TABLE IF NOT EXISTS listing_price_history (
  id          SERIAL PRIMARY KEY,
  listing_id  INT NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
  price       INT NOT NULL,
  changed_at  DATE NOT NULL
);

-- 매물별 확인할 사항 체크 상태 (항목 내용은 문서 근거 검색으로 매번 생성)
-- 현장 메모: 중개사가 직접 적는 매물 정보. 질문 검색에서 매물을 찾을 때 함께 본다
CREATE TABLE IF NOT EXISTS listing_notes (
  id          SERIAL PRIMARY KEY,
  listing_id  INT NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
  user_id     INT REFERENCES users(id),
  text        TEXT NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS listing_notes_idx ON listing_notes (listing_id, created_at DESC);

CREATE TABLE IF NOT EXISTS listing_checks (
  listing_id  INT NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
  key         TEXT NOT NULL,
  checked_by  INT REFERENCES users(id),
  checked_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (listing_id, key)
);

-- 거래 건 = 매물 × 고객 × 단계
CREATE TABLE IF NOT EXISTS deals (
  id                SERIAL PRIMARY KEY,
  tenant_id         INT NOT NULL REFERENCES tenants(id),
  listing_id        INT NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
  customer_id       INT NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
  agent_id          INT NOT NULL REFERENCES users(id),
  stage             TEXT NOT NULL DEFAULT 'intro'
                    CHECK (stage IN ('intro', 'visit', 'nego', 'contract', 'done', 'dropped')),
  next_action       TEXT,
  dropped_reason    TEXT,
  stage_changed_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (listing_id, customer_id)
);
CREATE INDEX IF NOT EXISTS deals_tenant_idx ON deals (tenant_id, stage);

CREATE TABLE IF NOT EXISTS deal_events (
  id          SERIAL PRIMARY KEY,
  deal_id     INT NOT NULL REFERENCES deals(id) ON DELETE CASCADE,
  from_stage  TEXT,
  to_stage    TEXT NOT NULL,
  user_id     INT REFERENCES users(id),
  at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 공개데이터: 아파트 매매 실거래가 (과거 신고 거래, 현재 호가 아님)
CREATE TABLE IF NOT EXISTS apt_trades (
  id            SERIAL PRIMARY KEY,
  lawd_cd       TEXT NOT NULL,
  district      TEXT NOT NULL,
  dong          TEXT,
  complex_name  TEXT NOT NULL,
  area_m2       NUMERIC(6,2) NOT NULL,
  price         INT NOT NULL,
  deal_date     DATE NOT NULL,
  floor         INT,
  source        TEXT NOT NULL,
  collected_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (lawd_cd, complex_name, area_m2, price, deal_date, floor)
);

-- 공공데이터: 아파트 전월세 실거래가. 공공 원천이므로 tenant와 무관하게 공유한다.
CREATE TABLE IF NOT EXISTS apt_rent_trades (
  id                 BIGSERIAL PRIMARY KEY,
  source_key         TEXT NOT NULL UNIQUE,
  lawd_cd            TEXT NOT NULL,
  district           TEXT NOT NULL,
  dong               TEXT,
  jibun              TEXT,
  complex_name       TEXT NOT NULL,
  area_m2            NUMERIC(8,2) NOT NULL,
  floor              INT,
  contract_date      DATE NOT NULL,
  deposit            INT NOT NULL,
  monthly_rent       INT NOT NULL DEFAULT 0,
  rent_type          TEXT NOT NULL CHECK (rent_type IN ('jeonse', 'monthly')),
  contract_type      TEXT,
  contract_term      TEXT,
  renewal_right_used TEXT,
  previous_deposit   INT,
  previous_rent      INT,
  build_year         INT,
  source             TEXT NOT NULL,
  raw_payload        JSONB NOT NULL,
  collected_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS apt_rent_lookup_idx
  ON apt_rent_trades (lawd_cd, complex_name, area_m2, contract_date DESC);
CREATE INDEX IF NOT EXISTS apt_rent_type_idx
  ON apt_rent_trades (rent_type, contract_date DESC);

-- K-apt 공동주택 기본정보. 전체 사무소가 공유하는 원천 단지 마스터다.
CREATE TABLE IF NOT EXISTS apartment_complexes (
  kapt_code       TEXT PRIMARY KEY,
  name            TEXT NOT NULL,
  address         TEXT,
  road_address    TEXT,
  sale_type       TEXT,
  heating_type    TEXT,
  approval_date   DATE,
  building_count  INT,
  household_count INT,
  total_area_m2   NUMERIC(14,2),
  source          TEXT NOT NULL,
  raw_payload     JSONB NOT NULL,
  collected_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS apartment_complexes_name_idx
  ON apartment_complexes USING gin (name gin_trgm_ops);

-- 건축HUB 건축물대장 표제부. operation/PK를 보존해 명세 변경과 확장에 대비한다.
CREATE TABLE IF NOT EXISTS building_register_records (
  source_key        TEXT PRIMARY KEY,
  source_record_id  TEXT,
  operation         TEXT NOT NULL DEFAULT 'getBrTitleInfo',
  sigungu_cd        TEXT NOT NULL,
  bjdong_cd         TEXT NOT NULL,
  plat_gb_cd        TEXT,
  bun               TEXT,
  ji                TEXT,
  register_kind     TEXT,
  building_name     TEXT,
  lot_address       TEXT,
  road_address      TEXT,
  main_purpose      TEXT,
  structure         TEXT,
  total_area_m2     NUMERIC(14,2),
  floor_area_m2     NUMERIC(14,2),
  household_count   INT,
  approval_date     DATE,
  source            TEXT NOT NULL,
  raw_payload       JSONB NOT NULL,
  collected_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE building_register_records ADD COLUMN IF NOT EXISTS source_record_id TEXT;
CREATE INDEX IF NOT EXISTS building_register_address_idx
  ON building_register_records (sigungu_cd, bjdong_cd, bun, ji);
CREATE INDEX IF NOT EXISTS building_register_name_idx
  ON building_register_records USING gin (building_name gin_trgm_ops);

-- TAGO 지하철역 검색 결과. 역 ID와 노선을 함께 식별자로 쓴다.
CREATE TABLE IF NOT EXISTS subway_stations (
  source_key       TEXT PRIMARY KEY,
  station_id       TEXT NOT NULL,
  station_name     TEXT NOT NULL,
  route_id         TEXT,
  route_name       TEXT,
  source           TEXT NOT NULL,
  raw_payload      JSONB NOT NULL,
  collected_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS subway_stations_name_idx
  ON subway_stations USING gin (station_name gin_trgm_ops);

-- 문서 근거 (자료실). tenant_id NULL = 공용 공개 문서
CREATE TABLE IF NOT EXISTS documents (
  id              SERIAL PRIMARY KEY,
  tenant_id       INT REFERENCES tenants(id),
  source_type     TEXT NOT NULL CHECK (source_type IN ('law', 'policy', 'office', 'news')),
  title           TEXT NOT NULL,
  publisher       TEXT NOT NULL,
  url             TEXT,
  published_at    DATE NOT NULL,
  effective_date  DATE,
  region          TEXT,
  license         TEXT,
  facts           JSONB NOT NULL DEFAULT '{}',
  content_hash    TEXT NOT NULL,
  raw_path        TEXT,
  embed_model     TEXT NOT NULL,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- 중개사가 자료실에 직접 추가한 사무소 자료의 작성자 (기존 DB에도 적용)
ALTER TABLE documents ADD COLUMN IF NOT EXISTS created_by INT REFERENCES users(id);
CREATE UNIQUE INDEX IF NOT EXISTS documents_hash_idx ON documents (content_hash, COALESCE(tenant_id, 0));

CREATE TABLE IF NOT EXISTS chunks (
  id           SERIAL PRIMARY KEY,
  document_id  INT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  tenant_id    INT REFERENCES tenants(id),
  ord          INT NOT NULL,
  location     TEXT NOT NULL,
  text         TEXT NOT NULL,
  embedding    vector(384) NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_trgm_idx ON chunks USING gin (text gin_trgm_ops);
CREATE INDEX IF NOT EXISTS chunks_tenant_idx ON chunks (tenant_id);

CREATE TABLE IF NOT EXISTS ingest_jobs (
  id           SERIAL PRIMARY KEY,
  tenant_id    INT REFERENCES tenants(id),
  kind         TEXT NOT NULL,
  status       TEXT NOT NULL,
  detail       TEXT,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at  TIMESTAMPTZ
);

-- 고객 자료 (비교표·문의 답변). 작성 → 검토 → 승인 → 전달
CREATE TABLE IF NOT EXISTS reports (
  id               SERIAL PRIMARY KEY,
  tenant_id        INT NOT NULL REFERENCES tenants(id),
  customer_id      INT NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
  kind             TEXT NOT NULL CHECK (kind IN ('compare', 'answer')),
  title            TEXT NOT NULL,
  question         TEXT,
  state            TEXT NOT NULL DEFAULT 'draft' CHECK (state IN ('draft', 'review', 'approved', 'shared')),
  version          INT NOT NULL DEFAULT 1,
  listings         JSONB NOT NULL DEFAULT '[]',
  sources          JSONB NOT NULL DEFAULT '[]',
  gate             JSONB NOT NULL DEFAULT '{}',
  generator        TEXT NOT NULL,
  created_by       INT REFERENCES users(id),
  approved_by      INT REFERENCES users(id),
  approved_at      TIMESTAMPTZ,
  share_token      TEXT UNIQUE,
  share_expires_at TIMESTAMPTZ,
  share_views      INT NOT NULL DEFAULT 0,
  share_last_view  TIMESTAMPTZ,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS reports_customer_idx ON reports (customer_id);

CREATE TABLE IF NOT EXISTS report_versions (
  id          SERIAL PRIMARY KEY,
  report_id   INT NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
  version     INT NOT NULL,
  opinion     TEXT NOT NULL,
  to_check    JSONB NOT NULL DEFAULT '[]',
  note        TEXT NOT NULL,
  created_by  INT REFERENCES users(id),
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (report_id, version)
);

-- 근거·수정·승인·단계 변경 이벤트. 고객 개인정보는 payload에 넣지 않는다.
CREATE TABLE IF NOT EXISTS audit_events (
  id          BIGSERIAL PRIMARY KEY,
  tenant_id   INT,
  user_id     INT,
  request_id  TEXT,
  event       TEXT NOT NULL,
  entity      TEXT NOT NULL,
  entity_id   INT,
  payload     JSONB NOT NULL DEFAULT '{}',
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS audit_entity_idx ON audit_events (entity, entity_id);

-- Hood AI: 사무소별 설정, 질문 대화(세션)와 질문·답변 기록
CREATE TABLE IF NOT EXISTS ai_settings (
  tenant_id     INT PRIMARY KEY REFERENCES tenants(id),
  source_types  TEXT[] NOT NULL DEFAULT ARRAY['law','policy','office','news'],
  detail_count  INT NOT NULL DEFAULT 3 CHECK (detail_count BETWEEN 1 AND 5),
  near_miss     BOOLEAN NOT NULL DEFAULT true,
  monthly_limit INT CHECK (monthly_limit IS NULL OR monthly_limit > 0),
  updated_by    INT REFERENCES users(id),
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS ai_sessions (
  id          SERIAL PRIMARY KEY,
  tenant_id   INT NOT NULL REFERENCES tenants(id),
  user_id     INT NOT NULL REFERENCES users(id),
  title       TEXT NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ai_sessions_user_idx ON ai_sessions (user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS ai_messages (
  id               SERIAL PRIMARY KEY,
  session_id       INT NOT NULL REFERENCES ai_sessions(id) ON DELETE CASCADE,
  question         TEXT NOT NULL,
  effective_query  TEXT NOT NULL,           -- 이어 묻기('그중 7억 이하만')를 앞 질문과 합친 실제 질문
  dropped          TEXT[] NOT NULL DEFAULT '{}',
  result           JSONB NOT NULL,
  generator        TEXT NOT NULL,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ai_messages_session_idx ON ai_messages (session_id, id);
CREATE INDEX IF NOT EXISTS ai_messages_created_idx ON ai_messages (created_at);

-- 매물 ↔ 공공 원천 연결 (설계서 8.2 entity_links). 후보는 시스템이 제시하고, 확정은 사람이 한다(자동 확정 없음).
CREATE TABLE IF NOT EXISTS entity_links (
  id            SERIAL PRIMARY KEY,
  tenant_id     INT NOT NULL REFERENCES tenants(id),
  listing_id    INT NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
  kind          TEXT NOT NULL CHECK (kind IN ('complex', 'building', 'station')),
  entity_key    TEXT NOT NULL,             -- complex: kapt_code, building: source_key, station: station_id
  label         TEXT NOT NULL,
  match_method  TEXT NOT NULL DEFAULT 'manual' CHECK (match_method IN ('manual', 'suggested')),
  confidence    NUMERIC(4,3),
  confirmed_by  INT REFERENCES users(id),
  confirmed_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (listing_id, kind)
);
CREATE INDEX IF NOT EXISTS entity_links_tenant_idx ON entity_links (tenant_id, kind);

-- 검색 추적 (설계서 14.3). 질문 원문은 넣지 않고 해시만 남긴다.
-- LLM 호출 기록: 모델·토큰 수·응답 시간만 (질문 원문·고객 정보 없음). 요청 1건당 비용 산출용
CREATE TABLE IF NOT EXISTS llm_calls (
  id                 BIGSERIAL PRIMARY KEY,
  tenant_id          INT NOT NULL REFERENCES tenants(id),
  user_id            INT REFERENCES users(id),
  purpose            TEXT NOT NULL,          -- search | report
  provider           TEXT NOT NULL,          -- factchat | anthropic
  model              TEXT NOT NULL,
  prompt_tokens      INT,
  completion_tokens  INT,
  latency_ms         INT NOT NULL,
  ok                 BOOLEAN NOT NULL,
  created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS llm_calls_tenant_idx ON llm_calls (tenant_id, created_at);

CREATE TABLE IF NOT EXISTS retrieval_traces (
  id             BIGSERIAL PRIMARY KEY,
  tenant_id      INT NOT NULL REFERENCES tenants(id),
  user_id        INT REFERENCES users(id),
  query_hash     TEXT NOT NULL,
  routes         TEXT[] NOT NULL DEFAULT '{}',
  evidence_ids   TEXT[] NOT NULL DEFAULT '{}',
  gate_status    TEXT NOT NULL,
  listing_count  INT NOT NULL DEFAULT 0,
  stale_count    INT NOT NULL DEFAULT 0,
  latency_ms     INT NOT NULL,
  generator      TEXT NOT NULL,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS retrieval_traces_tenant_idx ON retrieval_traces (tenant_id, created_at DESC);

-- ===== v0.4 (PRD 1단계): 전월세·매물 유형, 의뢰인(집주인)·의뢰, 연락처 암호화, 계정 정지·인계 =====
-- 매물 금액: 매매가(price) · 전세 보증금 · 월세 보증금/월세. 한 매물을 여러 거래 종류로 내놓을 수 있다 (만원 단위)
ALTER TABLE listings ALTER COLUMN price DROP NOT NULL;
ALTER TABLE listings ADD COLUMN IF NOT EXISTS jeonse_deposit  INT;
ALTER TABLE listings ADD COLUMN IF NOT EXISTS monthly_deposit INT;
ALTER TABLE listings ADD COLUMN IF NOT EXISTS monthly_rent    INT;
ALTER TABLE listings ADD COLUMN IF NOT EXISTS property_type   TEXT NOT NULL DEFAULT 'apartment';
ALTER TABLE listings ADD COLUMN IF NOT EXISTS supply_m2       NUMERIC(6,2);
ALTER TABLE listings ADD COLUMN IF NOT EXISTS rooms           SMALLINT;
ALTER TABLE listings ADD COLUMN IF NOT EXISTS baths           SMALLINT;
ALTER TABLE listings ADD COLUMN IF NOT EXISTS facing          TEXT;
ALTER TABLE listings ADD COLUMN IF NOT EXISTS maintenance_fee INT;      -- 월 관리비 (만원)
ALTER TABLE listings ADD COLUMN IF NOT EXISTS maintenance_note TEXT;    -- 관리비 포함 항목
ALTER TABLE listings ADD COLUMN IF NOT EXISTS parking         TEXT;
ALTER TABLE listings ADD COLUMN IF NOT EXISTS move_in         TEXT;     -- 입주 가능일 (날짜·즉시·협의)
ALTER TABLE listings ADD COLUMN IF NOT EXISTS loan_amount     INT;      -- 융자 (만원)
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'listings_amount_chk') THEN
    ALTER TABLE listings ADD CONSTRAINT listings_amount_chk CHECK (
      price IS NOT NULL OR jeonse_deposit IS NOT NULL OR (monthly_deposit IS NOT NULL AND monthly_rent IS NOT NULL));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'listings_property_type_chk') THEN
    ALTER TABLE listings ADD CONSTRAINT listings_property_type_chk CHECK (
      property_type IN ('apartment', 'officetel', 'villa', 'house', 'oneroom', 'commercial'));
  END IF;
END $$;

-- 고객: 전세·월세 고객의 월세 한도. 연락처는 암호문(phone_enc)과 끝 4자리만 둔다 (phone 평문 칸은 기동 시 옮기고 비운다)
ALTER TABLE customers ADD COLUMN IF NOT EXISTS monthly_rent_max   INT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS phone_enc          TEXT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS phone_last4        TEXT;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS privacy_consent_at TIMESTAMPTZ;

-- 계정 정지: 정지된 계정은 로그인·기존 토큰 모두 막힌다
ALTER TABLE users ADD COLUMN IF NOT EXISTS active      BOOLEAN NOT NULL DEFAULT true;
ALTER TABLE users ADD COLUMN IF NOT EXISTS disabled_at TIMESTAMPTZ;
-- 비밀번호를 바꾼 시각. 그 전에 발급된 토큰은 더 쓸 수 없다
ALTER TABLE users ADD COLUMN IF NOT EXISTS password_changed_at TIMESTAMPTZ;

-- 의뢰인(집주인·매도인·임대인). 한 사람이 여러 매물을 맡길 수 있다
CREATE TABLE IF NOT EXISTS owners (
  id                 SERIAL PRIMARY KEY,
  tenant_id          INT NOT NULL REFERENCES tenants(id),
  name               TEXT NOT NULL,
  phone_enc          TEXT,
  phone_last4        TEXT,
  relation           TEXT NOT NULL DEFAULT '본인',
  memo               TEXT,
  privacy_consent_at TIMESTAMPTZ,
  created_by         INT REFERENCES users(id),
  created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS owners_tenant_idx ON owners (tenant_id);

-- 의뢰 조건과 방문 안내 (매물당 하나). 출입 정보·세입자 연락처는 암호문으로만 둔다
CREATE TABLE IF NOT EXISTS mandates (
  listing_id         INT PRIMARY KEY REFERENCES listings(id) ON DELETE CASCADE,
  tenant_id          INT NOT NULL REFERENCES tenants(id),
  owner_id           INT NOT NULL REFERENCES owners(id),
  kind               TEXT NOT NULL DEFAULT 'general' CHECK (kind IN ('general', 'exclusive')),
  starts_on          DATE,
  ends_on            DATE,
  price_flex         TEXT,          -- 가격 조정 여지
  move_out           TEXT,          -- 희망 입주·명도 시기
  occupancy          TEXT NOT NULL DEFAULT 'vacant' CHECK (occupancy IN ('vacant', 'owner', 'tenant')),
  tenant_phone_enc   TEXT,
  tenant_phone_last4 TEXT,
  visit_rule         TEXT,          -- 방문 가능 시간·연락 방법
  access_enc         TEXT,          -- 출입 비밀번호·열쇠 위치
  updated_by         INT REFERENCES users(id),
  updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS mandates_owner_idx ON mandates (owner_id);

-- 사무소 설정 (관리자)
CREATE TABLE IF NOT EXISTS office_settings (
  tenant_id          INT PRIMARY KEY REFERENCES tenants(id),
  contact_owner_only BOOLEAN NOT NULL DEFAULT false,   -- 고객 연락처는 담당 중개사·관리자만 볼 수 있게
  updated_by         INT REFERENCES users(id),
  updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
