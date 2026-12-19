# 중개메이트

여러 중개사가 매물과 고객을 함께 보는 부동산 사무소를 위한 업무 도구입니다.

- **지도**: 매물이 고객과의 거래에서 어느 단계에 있는지(소개 → 방문 → 협의 → 계약 → 완료)를 색과 칸으로 보여 줍니다.
- **고객 자료**: 비교표와 문의 답변을 근거 출처가 달린 문서로 만들고, 승인한 판만 인쇄·PDF나 링크로 고객에게 보냅니다.

구성은 **웹 화면 + FastAPI + 자동 수집기(rag-refresh) + PostgreSQL(pgvector)**입니다. 캐시, 메시지 큐, 별도 벡터 DB는 두지 않습니다.
설계 배경은 `docs/redesign.md`, API 계약은 `docs/API.md`, 클릭 시안은 `docs/prototype/index.html`에 있습니다.

[RAG 운영 가이드](docs/RAG_OPERATIONS.md)에서 자동 수집 주기, 벡터 적재 확인 SQL, 자료실·채팅·관리자 화면 점검과 배포 절차를 확인할 수 있습니다.

## 실행 (Docker)

```bash
cp .env.example .env          # DATA_GO_KR_SERVICE_KEY, JWT_SECRET 등 설정
# .env에 LLM_PROVIDER=none을 명시 (아주LLM 연동 전)
docker compose up -d --build
```

### 공공데이터 API 키

2026-12-18 기준 신청·승인 조건과 MVP 대응은 [외부 API 확보 및 이용 조건](docs/API_ACCESS.md)을 참고합니다.

공공데이터포털에서 승인된 API들은 `.env`의 `DATA_GO_KR_SERVICE_KEY` **한 값**을 함께 사용합니다. 포털에 표시되는 Encoding 키와 Decoding 키 중 어느 쪽이든 넣을 수 있으며, 키를 코드나 Git에 커밋하지 않습니다.

```bash
cp .env.example .env
# .env의 DATA_GO_KR_SERVICE_KEY= 뒤에 본인의 키 입력
python scripts/check_public_data_config.py
# 선택: 키 값을 출력하지 않고 승인 API의 실제 인증 응답 점검
python scripts/smoke_public_data_live.py
```

진단 명령은 키 값을 출력하지 않고 `SET`/`MISSING`만 표시합니다. 키가 `SET`이어도 아래 데이터셋은 각각 공공데이터포털 마이페이지에서 활용신청 승인을 받아야 합니다.

- `15126468` 아파트 매매 실거래가
- `15126474` 아파트 전월세 실거래가
- `15058453` 공동주택 기본정보(K-apt)
- `15134735` 건축HUB 건축물대장
- `15098554` TAGO 지하철정보

다음 연동은 공공데이터포털 공통 키로 대체되지 않습니다.

- 현행법령 본문(`15057358`): 국가법령정보 공동활용에서 발급받은 기관 ID를 `LAW_GO_KR_OC`에 입력
- VWorld 지도·공간정보(`15058805`): VWorld 개발자센터의 `VWORLD_API_KEY`와 신청 시 등록한 `VWORLD_API_DOMAIN`을 함께 입력
- 도로명주소 검색: 도로명주소 개발자센터에서 발급받은 `JUSO_API_KEY` 입력. 좌표제공 API는 별도 승인키와 연동 방식 확정이 필요합니다.

핵심 매물 업무는 이 별도 설정이 없어도 동작합니다.

### 지도: 네이버 지도 (없으면 OpenStreetMap)

지도는 네이버 클라우드 플랫폼의 **Maps(Dynamic Map)**로 그립니다.

1. 네이버 클라우드 콘솔 > AI·NAVER API(또는 Maps) > Application에서 앱을 만들고 **Dynamic Map**을 선택합니다.
2. **Web 서비스 URL**에 화면 주소를 모두 등록합니다. 예: `https://junggae-mate.kro.kr`, `https://junggae-mate.pages.dev`, 개발용 `http://localhost:5173`, 서버가 화면을 함께 내려줄 때 `http://localhost:8000`
3. 서버 `.env`에 `NAVER_CLIENT_ID`(필수)와 `NAVER_CLIENT_SECRET`을 넣고 app 컨테이너를 다시 시작합니다.

- 화면은 Client ID만 `/api/public-config`에서 받아 지도 스크립트(`ncpKeyId`)에 씁니다. Client ID는 원래 브라우저에 보이는 공개 값입니다.
- `NAVER_CLIENT_SECRET`은 지오코딩 같은 서버 전용 REST API용입니다. 화면에 내보내지 않고, 지금 지도 표시에는 쓰지 않습니다.
- Client ID가 없거나 인증이 실패하면(등록하지 않은 화면 주소 등) 지도는 자동으로 OpenStreetMap으로 바뀝니다. 브라우저 콘솔에 "네이버 지도 인증 실패" 안내가 남습니다.

- 작업 화면: http://localhost:8000/app.html (http://localhost:8000 도 같은 곳으로 이동)
- API 문서(OpenAPI): http://localhost:8000/docs
- 고객용 공개 링크: `http://localhost:8000/r/{token}` (승인 후 "링크로 보내기"로 만들어지며 7일 유효)

시드 계정 (비밀번호는 모두 `demo1234`):

| 계정 | 이름 | 역할 |
|---|---|---|
| `agent@hanul.test` | 김선용 | 중개사 (하늘공인중개사사무소) |
| `park@hanul.test` | 박지은 | 중개사 (같은 사무소) |
| `lee@hanul.test` | 이도현 | 중개사 (같은 사무소) |
| `admin@hanul.test` | 하늘 관리자 | 관리자 (문서 등록, 감사 기록) |
| `agent@other.test` | 이연희 | 다른 사무소 (데이터 분리 확인용) |

시드의 매물·실거래가·정책·기사는 모두 **예시 데이터**입니다. 정책·기사 문서 제목에는 `[샘플]`을 붙였습니다.

## 화면

| 메뉴 | 하는 일 |
|---|---|
| **Hood AI** (맨 왼쪽 메뉴) | 모든 질문의 입구. 누를 때마다 새 대화(Hood Chat)로 시작하고, 하던 대화는 왼쪽 '이전 대화'에서 엽니다. "안녕하세요, 이름" 아래 입력창(자료 추가 · 기사 포함 · 보내기). 대화처럼 이어 묻기("그중 7억 이하만"), 답마다 맞는 매물·작은 지도·출처 각주, [지도에서 보기]로 지도에 맞는 매물 강조. 마우스를 올리면 보고서·사용량(검색 경로·응답 시간 포함)·설정 |
| **Ask Hood** (이름 왼쪽, `/` 키) | 어느 화면에서든 오른쪽 패널로 바로 묻기. 패널의 대화는 Hood AI 화면과 따로 이어지며, 패널 안 시계 아이콘으로 이전 대화를 불러와 이어 묻기 |
| **지도** | 단계별 색 핀(칸 = 진행 정도, 숫자 = 연결된 고객 수), 내 매물/사무소 전체, 단계 필터, **거래 종류 필터(매매·전세·월세)**. 핀을 누르면 왼쪽에 거래(단계 변경), **확인할 사항**(출처 연결), **현장 메모**(사무소 누구나 작성, 질문 검색에 쓰임), **의뢰인·방문 안내**(집주인 연락처·의뢰 조건·출입 정보, 가림 표시 후 [보기]), 매물 정보. 지도를 눌러 매물 등록(아파트·오피스텔·빌라·원룸 등, 매매가·전세 보증금·월세를 함께 내놓을 수 있음) |
| **공공데이터** (관리자) | 매매·전월세·K-apt·건축물대장·지하철 데이터를 서버의 공공데이터포털 키로 수집하고 최근 작업의 완료·실패 상태를 확인. API 키 값은 브라우저에 전달하지 않음 |
| **거래** | 단계별 보드, 내 거래/사무소 전체, 단계 이동 |
| **고객** | 찾는 조건(매수 예산 / 전세·월세 보증금·월세 한도), 거래, 고객 자료, 상담 기록. 연락처는 끝 4자리만 보이고 [보기]로 원문(감사 기록), 개인정보 동의 기록. [조건에 맞는 매물 지도에서 보기] [비교표 작성] [문의 답변 작성] |
| **사무소** (관리자) | 중개사 계정 추가, 계정 정지(로그인·기존 토큰 즉시 차단) + 담당 고객·매물·진행 중 거래 인계, 고객 연락처를 담당 중개사만 보게 하는 설정 |
| **자료실** | 법령·정책·사무소 문서·기사 검색, 원문 확인, 고객 문의 답변에 인용, [이 내용으로 질문하기], **[자료 추가]**(중개사가 단지 정보·학구도 확인 결과 등을 직접 적으면 바로 검색 근거가 됨), (관리자) 파일 등록 |
| **고객 자료** | A4 문서. 본문 각주 → 출처 목록. 작성 → 검토 → 승인 → 인쇄/PDF·링크 |

### 문서 근거 검색(RAG)을 쓰는 곳

0. **질문 검색**: 질문에서 조건(지역·가격·면적·역 거리·평형)과 바라는 점(학교·공원·조용한·남향 등)을 뽑아 매물을 SQL로 거르고, 바라는 점은 매물 설명·현장 메모·단지 이름이 나오는 사무소 자료에서 찾아 순위를 매깁니다. 법령·정책·기사는 문서 검색 + 근거 게이트로 붙이고, 실거래가는 SQL로 붙입니다. 조건을 모두 만족하는 매물이 없으면 조건을 조금 넓혀 "조건에 가까운 매물"과 차이를 보여 줍니다. (`backend/app/assistant.py`)
1. **매물 › 확인할 사항**: 매물의 가격·지역·거래 단계에 맞는 항목을 자료실 문서에서 찾아 출처와 함께 보여 줍니다. 예를 들어 계약 단계가 되면 "30일 이내 거래 신고"가 거래신고법 조문과 함께 나타납니다.
2. **고객 자료**: 문장마다 출처 각주를 답니다. 근거가 없는 내용은 본문에 넣지 않고 "추가로 확인할 사항"으로 보냅니다.
3. **자료실**: 직접 검색합니다. 중개사가 추가한 사무소 자료와 현장 메모도 같은 근거로 쓰입니다.

자료 간 불일치(예: 기사와 공식 안내의 시행일 차이)나 시행 전 정책은 근거 게이트가 결정론적으로 표시합니다.

### 권한 (기본값)

- 사무소 전원이 모든 매물·고객·거래를 볼 수 있습니다.
- 거래 단계 변경은 **거래 담당·매물 담당 중개사나 관리자**만 할 수 있습니다.
- 매물 수정·거래 종료는 **매물 담당이나 관리자**만 할 수 있습니다.
- 고객 자료 승인은 **고객 담당이나 관리자**만 할 수 있습니다.
- 한 매물이 계약 단계가 되어도 같은 매물의 다른 거래는 **자동으로 무산 처리하지 않고** 안내만 합니다.
- 의뢰인·방문 안내는 사무소 누구나 보고(방문 약속에 필요), **매물 담당이나 관리자**만 고칩니다.

### 개인정보 (연락처·출입 정보)

- 고객·의뢰인·세입자 연락처와 출입 비밀번호는 **암호문으로만 저장**합니다(`DATA_ENCRYPTION_KEY`, 비우면 `JWT_SECRET`에서 파생한 키). 예전 버전의 평문 연락처는 기동할 때 암호문으로 옮기고 지웁니다.
- 목록·상세에는 끝 4자리만(`***-****-1234`) 보이고, [보기]를 누를 때만 원문을 내려주며 **볼 때마다 감사 기록**(무엇을 봤는지만)을 남깁니다.
- 출입 정보는 매물을 거래 종료하면 자동으로 지웁니다. 이 정보들은 질문 검색·고객 자료·LLM 프롬프트에 넣지 않습니다.
- 관리자가 '고객 연락처는 담당 중개사와 관리자만 보기'를 켜면 다른 중개사에게는 가림 표시도 보이지 않습니다.

## 테스트

```bash
docker compose up -d db
docker compose run --rm app python -m pytest -q     # API 통합 테스트 (테스트 전용 DB mate_test를 매번 새로 만듦)

# 작업 화면 E2E는 운영 DB를 건드리지 않도록 별도 프로젝트(포트 18000)에서 깨끗한 시드로 돌린다
docker compose -p junggae-mate-e2e down -v && APP_PORT=18000 docker compose -p junggae-mate-e2e up -d --build
APP_URL=http://localhost:18000 python e2e_app.py     # 로컬 Chrome + Playwright
python test_workflow.py                              # 초기 워크플로우 시안(index.html) 테스트

cd frontend && npm ci && npm run typecheck && npm run build   # 화면 타입 검사·빌드 (Docker 이미지는 이 빌드를 자동으로 포함)
```

화면 개발은 `cd frontend && npm run dev` → http://localhost:5173/app.html (`/api`는 8000으로 넘김). 자세한 규칙은 [frontend/README.md](frontend/README.md).

## 배포 (화면 Cloudflare Pages + API 서버 직접 운영)

- **화면**: Cloudflare Pages `junggae-mate` → https://junggae-mate.kro.kr (CNAME → `junggae-mate.pages.dev`). 인증서는 Cloudflare가 자동 발급·갱신. 자세한 내용은 [frontend/README.md](frontend/README.md)
- **API 서버**: `docker compose --profile https up -d` — nginx가 443으로 받아 `app:8000`으로 넘기고, acme.sh가 Let's Encrypt 인증서를 443의 TLS-ALPN-01 확인으로 자동 발급·갱신한다 (`kro.kr` 공유 한도 `rateLimited`에 걸리면 로그의 retry after 이후 acme 재시작) ([deploy/nginx/nginx.conf](deploy/nginx/nginx.conf), [deploy/acme/entrypoint.sh](deploy/acme/entrypoint.sh))

> 도메인 대신 **서버 공인 IP**로도 된다: `API_DOMAIN=49.247.130.188`, `PUBLIC_BASE_URL=https://49.247.130.188`, 화면의 `API_URL=https://49.247.130.188`.
> Let's Encrypt 단기 인증서(약 6일)를 받아 2~3일마다 자동 갱신하며, `kro.kr` 공유 도메인의 주 50장 한도와 무관하다.

API 서버 `.env` (예시는 [.env.example](.env.example)):

```bash
API_DOMAIN=api-junggae-mate.kro.kr            # A 레코드 → 서버 공인 IP, 443 포트 개방
ACME_EMAIL=<인증서 안내 받을 이메일>           # 만료 안내 (선택)
COMPOSE_PROFILES=https                        # docker compose up -d만으로 nginx·acme까지
APP_PORT=127.0.0.1:8000            # 8000은 밖으로 열지 않고 nginx(443)만 공개
FORWARDED_ALLOW_IPS=*              # nginx가 알려 준 https를 앱이 믿도록
PUBLIC_BASE_URL=https://api-junggae-mate.kro.kr
CORS_ORIGINS=https://junggae-mate.kro.kr,https://junggae-mate.pages.dev
```

### 운영 모드로 처음 띄우기

운영 서버의 `.env`에는 아래를 더 둔다. `APP_ENV=production`이면 약한 `JWT_SECRET`(32자 미만·예시값), 빈 `DATA_ENCRYPTION_KEY`,
`SEED_ON_START=1`, 비밀번호가 아직 `demo1234`인 데모 계정 중 하나라도 있으면 **앱이 시작을 거부**한다.

```bash
APP_ENV=production
SEED_ON_START=0                    # 데모 사무소·계정·매물을 만들지 않는다
SIGNUP_ENABLED=0                   # 사무소 가입을 직접 받을 때만 1
JWT_SECRET=<openssl rand -base64 48>
DATA_ENCRYPTION_KEY=<openssl rand -base64 32>
```

새 DB에는 계정이 없으므로 첫 사무소와 관리자를 서버에서 만든다. 비밀번호는 명령줄 인자로 받지 않고 두 번 묻는다.
처음 만든 사무소가 tenant 1이 되어 `PLATFORM_TENANT_ID`(기본 1)와 맞고, 법령·정책 같은 **공개 자료 업로드**는 이 사무소 관리자만 할 수 있다.

```bash
docker compose exec app python -m app.manage create-office --office "하늘공인중개사사무소" --name "홍길동" --email admin@example.com
```

그 뒤 관리자가 **사무소** 화면에서 중개사 계정을 만들고, 각자 상단바의 이름을 눌러 비밀번호를 바꾼다.

#### 운영 데이터 초기 적재

새 운영 DB는 비어 있다(시드의 `[샘플]` 문서는 운영에 넣지 않는다). 아래 명령 하나로 공용 정책 문서와 공공데이터를 채운다.
다시 실행해도 같은 문서는 해시로 걸러지고 공공데이터는 갱신만 되므로, 실패한 항목이 있으면 그냥 다시 실행하면 된다.

```bash
docker compose exec app python -m app.manage bootstrap-public                 # 문서 + 공공데이터
docker compose exec app python -m app.manage bootstrap-public --only documents  # 한쪽만
```

- 목록은 `backend/data/bootstrap/public.json`. 문서는 정책브리핑(korea.kr) 정책뉴스처럼 **본문이 페이지에 있는** 공식 자료를 URL로 적는다.
  받을 때 페이지의 공공누리 표시를 확인해 `allowed_licenses`(기본 제1유형 출처표시)만 넣고, 제4유형(변경금지)이나 표시 없는 페이지는 건너뛴다.
  본문이 첨부 HWP/PDF에만 있는 보도자료 페이지는 본문이 짧아 실패로 남는다 → PDF 직접 주소를 쓰거나 관리자 화면에서 올린다.
- 공공데이터: `trades`·`rents`(법정동 5자리 코드 × 최근 N개월, 이번 달 제외), `buildings`(시군구·법정동), `subway_stations`, `complexes`(K-apt 단지코드).
  단지코드는 k-apt.go.kr에서 찾거나 공공데이터포털 '공동주택 단지 목록제공 서비스'를 활용 신청한 뒤 적는다.
- `bootstrap-public`의 기본 목록과 별도로 `rag-refresh`가 뉴스·정책을 회차 종료 3시간 뒤 다시 수집한다. 법령 MCP(`LAW_MCP_ENABLED=1`)는 주요 실무 질문을 약 하루마다 조회하고, 정책·법령 질문 때도 조회해 받은 조문을 공용 문서로 저장한다.
- 매물·의뢰인·사무소 내부 자료는 각 사무소가 화면에서 등록한다.

**주기 적재 (서버 cron)**: 새 달 실거래가·전월세와 목록에 추가한 문서를 받도록 매일 한 번 돌린다.
같은 문서는 다시 넣지 않고 공공데이터는 갱신만 하므로 매일 돌려도 쌓이지 않는다.

```bash
crontab -e
15 4 * * * /opt/junggae-mate/deploy/cron/refresh-public.sh >> /var/log/junggae-mate-refresh.log 2>&1
```

경로는 서버의 저장소 위치로 바꾼다. 새 정책 문서는 `public.json`에 URL을 더하고 커밋·`git pull`하면 다음 실행에 들어간다.

**시연용 샘플 (선택)**: 수업·시연처럼 실제 매물 없이 화면을 보여 줘야 하면, 기존 사무소에 샘플 매물·의뢰인·고객·거래·사무소 자료를 넣는다.
샘플은 모두 그 관리자가 담당하고 설명에 '시연용 샘플'이 붙는다. 공용 문서·공공데이터에는 섞지 않는다.
서울 25개 구 지하철역 주변 매물 153건(매매·전세·월세, 아파트·오피스텔·빌라)도 함께 넣어 사무소 계정에 나눠 맡긴다. 단지 이름은 가상이고 가격은 구별 시세 수준 근사값이다. 이미 시연 샘플이 있는 사무소에 다시 실행하면 서울 전역 매물만 더한다.

```bash
docker compose exec app python -m app.manage seed-demo --email admin@example.com
```

적재 뒤에는 운영 골든셋으로 확인한다(운영 계정 비밀번호는 명령줄이 아니라 환경변수로).

```bash
EVAL_EMAIL=admin@example.com EVAL_PASSWORD='...' py scripts/eval_golden.py --base https://api-junggae-mate.kro.kr/api --golden eval/golden_qa_prod.json
```

그다음 화면에 API 주소를 알려 준다: `cd frontend && npx wrangler pages secret put API_URL --project-name junggae-mate` → `https://api-junggae-mate.kro.kr` 입력 후 `npm run deploy`.

## 구조

```
docker-compose.yml        db(pgvector/pg16) + app(FastAPI, 빌드한 화면 포함)
backend/
  sql/schema.sql          고객·거래·매물·고객 자료·문서 테이블 (기동 시 멱등 실행)
  app/main.py             앱, request ID 미들웨어, 정적 파일 화이트리스트
  app/api.py              REST 라우트 (docs/API.md) + 공개 링크 /r/{token}
  app/workflow.py         거래 단계·권한, 매물별 확인할 사항, 고객 자료 상태·공유·인쇄 HTML
  app/assistant.py        질문 검색: 질문 이해 → 매물·실거래가(SQL) + 문서(RAG) → 출처 달린 답변과 맞는 매물
  app/places.py           질문 속 지역 이름(서울 구·동, 수도권 신도시) → 좌표·반경
  app/hood.py             Hood Chat: 대화 저장·이어 묻기, 사무소 설정, 사용량·검색 추적, 보고서 목록
  app/structured.py       구조화 공공데이터 evidence: 매물↔단지·건축물·역 연결(후보→사람 확정), 전월세·단지·건축물·노선 근거
  app/drafting.py         매물 조회, 고객 자료 본문(문장 + 출처 표시) 작성
  app/rag.py              수집·청킹·임베딩, 권한 필터 → 하이브리드 검색 → 재정렬 → 근거 게이트
  app/chunking.py         법령(조문)/정책(절)/FAQ/사무소/기사별 청킹
  app/embedding.py        384차원 문자 n-gram 해싱 임베딩 (외부 의존 없음)
  app/llm.py              아주LLM(FactChat, OpenAI 호환) / Anthropic(선택). 호출별 토큰 기록. 실패하면 고객 자료 작성만 503
  app/law_mcp.py          법제처 공식 법령 MCP 클라이언트: 상황 검색 → 조문 → 시행 예정 개정을 법령 근거로
  app/public_data.py      실거래가 API 어댑터 (시간초과 + 회로 차단기)
  app/public_catalog.py   공공데이터포털 공통 키·페이지네이션·데이터셋 지원 현황
  app/public_sources.py   전월세·K-apt·건축물대장·지하철 정규화·멱등 저장·캐시 조회
  app/seed.py             예시 데이터
  tests/                  API 통합 테스트
frontend/                 작업 화면 (React 19 + TypeScript + Vite + Tailwind v4, Bklit 차트, Motion·anime.js 움직임)
  src/App.tsx             로그인 / 상단바 + 주소(#/…)별 화면 + Ask Hood 패널
  src/lib, state, components   API·주소·표기·움직임 규칙, 로그인·알림·대화상자·출처 패널, 공통 부품
  src/features/           map 지도·매물 상세·공공데이터·지도 질문 결과, hood Hood Chat·Ask Hood·사용량 차트,
                          deals 거래 보드·단계 깔때기, customers 고객, library 자료실, report 고객 자료, public 관리자 수집
  src/components/charts/  Bklit 차트 원본 (shadcn 레지스트리)
index.html / script.js / styles.css   초기 워크플로우 시안 (정적)
docs/                     API 계약, 재설계안, 클릭 시안, 화면 이미지
e2e_app.py / test_workflow.py   브라우저 테스트
```

## 설계 원칙과 구현

| 원칙 | 구현 |
|---|---|
| 매물은 데이터로 비교 | 매물·실거래가는 SQL로 조회하며 벡터화하지 않음 |
| 설명은 근거와 연결 | 본문 문장마다 출처 id. 없는 id는 제거하고, 출처 없는 주장은 "추가로 확인할 사항"으로 보냄 |
| 모르면 단정하지 않음 | 공식 근거 없음·기사만 있음·시행 전·자료 간 불일치를 근거 게이트가 표시 |
| 승인은 사람이 | 작성 → 검토 → 승인(고객 담당) → 전달. 승인 후 수정 불가, 승인본만 인쇄·공유 |
| 근거 우선순위 | 법령 > 공식 정책 > 사무소 문서 > 기사(보조) |
| 검색 전에 차단 | SQL `WHERE`에서 사무소·지역·기준일을 먼저 거름 |
| 개인정보 | LLM 프롬프트·감사 기록에 고객 이름·연락처를 넣지 않음 |
| 장애 시 강등 | LLM 장애 시 고객 자료 작성만 503. 지도·거래·자료실은 정상 |
| 운영 기록 | `X-Request-ID`, 단계 변경·승인·공유·열람을 감사 기록과 고객 상담 기록에 남김 |

## LLM / 임베딩

- 생성 모델은 **아주LLM(FactChat) 게이트웨이**를 씁니다. OpenAI 호환 `/chat/completions`이며 `.env`에 `LLM_PROVIDER=factchat`, `FACTCHAT_BASE_URL`, `FACTCHAT_API_KEY`, `FACTCHAT_MODEL`(기본 `claude-sonnet-5-5`, 목록은 `{BASE_URL}/models`)을 넣습니다. ([API 확보 및 이용 조건](docs/API_ACCESS.md#4-아주llm-api-채택-결정))
- LLM은 코드가 찾은 근거 안에서 문장만 다시 쓰고, 결과는 코드가 출처 id로 검증합니다. 질문 검색은 LLM이 실패하면 규칙 기반 답변으로 계속하고, 고객 자료 작성만 503을 돌려줍니다. `LLM_PROVIDER=none`이면 규칙 기반 작성기만 씁니다.
- 호출마다 모델·토큰 수·응답 시간을 `llm_calls` 테이블에 남깁니다(질문 원문·고객 정보 없음). 이번 달 합계는 `GET /api/ai/usage`의 `llm_usage`에서 봅니다.
- 선택적 Anthropic 어댑터(`LLM_PROVIDER=anthropic`)는 남아 있지만 MVP 운영 설정에는 넣지 않습니다. OpenAI 직접 API는 생성과 임베딩 모두 사용하지 않습니다.

### 법령: 법제처 공식 법령 MCP

- 정책·법령 질문이면 백엔드가 `https://www.law.go.kr/lawmcp`(인증키 없음, 읽기 전용)를 직접 불러 **상황 검색 → 조문 전문 → 시행 예정 개정**을 받습니다(`backend/app/law_mcp.py`). LLM이 도구를 고르지 않습니다.
- 받은 조문은 공용 법령 문서로 저장돼 다른 근거와 똑같이 근거 게이트·출처 각주·원문 보기를 거칩니다. 인용한 조문에 시행 예정 개정이 있으면 "시행 이후 적용 여부 다시 확인"으로 표시됩니다.
- 질문의 전화번호·이메일은 지우고 보냅니다. 서버가 느리거나 오류면 60초간 부르지 않고 DB 문서만으로 답합니다. 끄려면 `LAW_MCP_ENABLED=0`.
- 법제처 REST API 키(`LAW_GO_KR_OC`)는 필요 없습니다. 임베딩은 현재 로컬 해싱 구현을 사용하며, 필요하면 BGE-M3로 변경하고 문서를 다시 인덱싱합니다.

### 평가: 골든 Q&A

- `eval/golden_qa.json`에 21문항이 있습니다. 법령 7, 정책 7, 사무소 3, 기사 1, 권한 경계 1, 근거 없음 2문항이며, 정답은 시드 문서와 법령 원문 기준입니다.
- 앱을 띄운 뒤 `py scripts/eval_golden.py`를 실행하면 실제 `/api/search`에 질문합니다. 정답률·근거 적중률·근거 부족 응답률·게이트 판정 일치·권한 위반·응답 시간(평균·p95)·LLM 토큰을 출력하고, 문항별 결과는 `eval/results/`에 저장합니다.
- 일부만 돌리려면 `--only law,policy` 또는 `--ids pol-04`를 씁니다. LLM이 켜져 있으면 문항마다 아주LLM 크레딧을 씁니다.

## 범위 밖

React 재구현, Redis·Celery, 별도 벡터 DB, OpenTelemetry, Kubernetes, MCP 필수 연동, OCR(스캔 PDF는 업로드 시 오류), 지도 위 경로·길찾기(네이버 지도는 표시만 사용), 알림(링크 열람 시 상담 기록에만 남음).
