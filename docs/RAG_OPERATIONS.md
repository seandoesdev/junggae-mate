# 중개메이트 RAG 운영 가이드

운영 담당자가 자동 수집 상태를 확인하고 자료실·채팅·관리자 화면 문제를 구분하는 절차다. 설계 배경은 [RAG 아키텍처](RAG_ARCHITECTURE.md), 환경 변수와 초기 구축은 [README](../README.md)를 참고한다.

## 1. 마지막으로 확인한 운영 상태

2026-12-19 KST 기준이다. 아래 수치는 당시 실행 결과이며 실시간 상태는 2절에서 확인한다.

| 확인 대상 | 결과 |
|---|---|
| 첫 배치 | 14시 29분에 기본 자료, 뉴스, 정책, 법령, 검색 검증 5개 작업 완료 |
| 공용 문서와 벡터 | 법령 29건·31개, 뉴스 4건·13개, 정책 8건·27개. 총 41건·71개 |
| 해당 회차 수집 | 뉴스 신규 2건, 정책 신규 1건, 법령 조회 결과 31건. 법령 조회 수에는 중복이 포함될 수 있다. |
| 검색 | 공용 문서 #50의 벡터 검색 및 출처 확인 성공. 사무소 4곳에서 유형별 대표 문서의 목록 노출과 제목 검색 확인 |
| API 서버 | 14시 52분경 앱 재기동 및 상태 검사 통과. 공용 자료 41건, 자동 작업 5건, 최근 자료 답변 인용 9건 확인 |
| 미확인 | 두 번째 정기 회차, 실제 사용자 브라우저의 화면, Cloudflare Pages 재배포, 서버 Git 동기화 완료 여부 |

서버는 기준 커밋 `bcf70b1`의 임시 복사본에 [수정본](https://github.com/seandoesdev/junggae-mate/commit/c155ab69107443f4ebefe54d60c25d488e77b3b8)의 파일 5개를 적용해 빌드했다. 로컬 Git 작업 폴더에는 이 변경이 남지 않는다. **동기화 전에 기존 폴더에서 일반 빌드를 실행하면 수정이 사라질 수 있다.** 당시 배치는 별도 Compose 설정으로 시작했다.

## 2. 운영 중 가장 먼저 확인할 것

기존 서버에서 다음 두 명령은 읽기 전용이다. `/home/junggae-rag-deploy`의 스크립트는 이 서버에 준비한 보조 파일이며 Git 체크아웃에 포함되지 않는다.

```bash
sudo /home/junggae-rag-deploy/check.sh
sudo /home/junggae-rag-deploy/inspect.sh
```

첫 명령은 컨테이너 상태, 작업 결과, 유형별 적재 수를 보여준다. 두 번째는 관리자 계정이 있는 사무소 최대 5곳에서 목록·답변 설정·제목 검색을 확인한다. 컨테이너가 실행 중이어도 마지막 완료 시각이 계속 갱신되는지 확인한다.

최신 [Compose 설정](../docker-compose.yml)을 쓰는 환경에서는 프로젝트 루트에서 다음 명령으로 직접 확인한다.

```bash
docker compose ps -a app rag-refresh
docker compose logs --tail 100 rag-refresh
docker compose exec -T db psql -U mate -d mate -v ON_ERROR_STOP=1 <<'SQL'
SELECT id, kind, status, finished_at AT TIME ZONE 'Asia/Seoul' AS finished_kst, detail
FROM ingest_jobs WHERE kind LIKE 'refresh:%' ORDER BY id DESC LIMIT 20;

SELECT d.source_type, count(DISTINCT d.id) AS docs, count(c.embedding) AS vectors,
       max(d.created_at) AT TIME ZONE 'Asia/Seoul' AS last_insert_kst
FROM documents d LEFT JOIN chunks c ON c.document_id=d.id AND c.tenant_id IS NULL
WHERE d.tenant_id IS NULL AND d.source_type IN ('law','news','policy')
  AND d.title NOT LIKE '[샘플]%'
GROUP BY d.source_type;
SQL
```

신규 자료가 없으면 마지막 적재 시각은 그대로일 수 있다. 배치 실행 여부는 작업 완료 시각으로 판정한다. 첫 회차가 14시 29분에 끝났다면 재시작이 없는 경우 다음 회차는 17시 29분경 시작한다.

## 3. 수집부터 답변까지

| 작업 | 실행 조건과 처리 범위 |
|---|---|
| `refresh:initial` | [기본 목록](../backend/data/bootstrap/public.json)의 문서만 읽는다. 최근 23시간 내 성공했다면 생략한다. |
| `refresh:news` | [정책뉴스](https://www.korea.kr/news/policyNewsList.do) 첫 목록에서 부동산 관련 기사 선별 |
| `refresh:policy` | [부처 브리핑](https://www.korea.kr/briefing/policyBriefingList.do) 첫 목록에서 관련 정책 선별 |
| `refresh:law` | `LAW_MCP_ENABLED=1`이면 법제처 MCP에 중개 실무 질문 8개를 조회한다. 최근 23시간 내 성공했다면 생략한다. |
| `refresh:index` | URL이 있는 공용 문서 한 건의 제목과 본문으로 재검색하고 같은 문서의 출처가 반환되는지 검사한다. |

[수집기](../backend/app/rag_refresh.py)는 앱 준비 후 시작하고 **회차 종료 3시간 뒤** 다시 실행한다. PostgreSQL 세션 잠금으로 중복 실행을 막는다. 개별 작업 실패는 다음 회차에서 다시 시도하며, 회차 전체 예외는 60초 뒤 재시도한다. 잠금으로 건너뛸 때도 종료 코드는 0일 수 있어 작업 기록을 함께 확인한다.

1. [본문 추출기](../backend/app/bootstrap.py)가 공공누리 제1유형과 본문 200자 이상을 확인한다. 첫 목록에서 밀려난 글, 첨부파일에만 있는 본문, 민간 언론사 전체 기사는 수집 범위에 포함되지 않는다.
2. [저장 및 검색 코드](../backend/app/rag.py)가 공용 범위와 사무소별로 본문 해시를 비교한다. 같은 본문은 중복 저장하지 않는다. 변경된 문서의 이전 버전은 자동 폐기되지 않는다.
3. [청킹](../backend/app/chunking.py) 후 제목과 본문을 [로컬 384차원 임베딩](../backend/app/embedding.py)으로 변환한다. PostgreSQL의 `documents`에 메타데이터, `chunks.embedding`에 pgvector를 저장한다. 문서 하나에서 여러 벡터가 생길 수 있다.
4. 일반 검색은 공용·사무소 권한, 기준일, 지역, 자료 유형, 임베딩 버전을 적용한다. 벡터 유사도 60%와 텍스트 유사도 40%를 결합하고 자료 유형별 우선순위를 반영한다.
5. [채팅](../backend/app/assistant.py)은 근거 충돌·시행 예정·근거 부족을 판정하고 인용을 붙인다. 명시적인 최근 자료 목록은 허용된 유형별로 게시일이 최신인 공용 문서 최대 3건씩을 직접 조회한다. 따라서 인용 9건 성공과 벡터 검색 검증은 각각 확인해야 한다.

법령은 질문 시에도 조회한다. 전체 법령 변경 이력을 보장하지 않으므로 법률 판단 전 원문과 시행일을 확인한다. 기사는 보조 근거다. 공용 자료에 고객 정보나 사무소 내부 자료를 넣지 않는다. 실거래가·매물·고객은 이 배치의 대상이 아니다.

## 4. 화면별 확인 방법

| 화면 | 확인 방법 | 누락 시 점검 |
|---|---|---|
| 자료실 | 공용 자료 필터를 누르고 유형별 제목으로 검색 | 검색어·유형 초기화 후 새로고침. `GET /api/documents`의 `public_source`, `indexed_at`과 `/api/evidence/search` 결과 확인 |
| AI 채팅 | 새 대화에서 “최근 수집한 공용 자료 보여줘”를 입력하고 인용 열기. 이어서 제목의 핵심어로 별도 질문 | 사무소 AI 설정, 기사 포함 여부, 선택한 유형 및 실제 출처 확인. 과거 대화는 자동 재생성되지 않는다. |
| 관리자 → 공공데이터 | 자료실 자동 수집 영역에서 최근 작업 확인 | 관리자 권한과 `GET /api/admin/jobs` 확인. 최근 50개 작업 범위 밖이면 SQL로 확인 |

공용 자료 필터는 샘플 제목을 제외한다. 전체 자료실에는 샘플과 해당 사무소 자료도 포함될 수 있다. API에 자료가 있는데 화면에 공용 자료 필터나 자동 수집 영역 자체가 없다면 화면 배포 버전과 `/config.json`의 API 주소를 먼저 확인한다.

## 5. 배포와 복구

### 기존 서버

1. `sudo /home/junggae-rag-deploy/sync.sh`로 GitHub main을 동기화한다. 이 스크립트는 필요시 Git 객체와 pack 디렉터리 권한을 보정하며, 로컬 추적 파일 수정이나 브랜치 분기가 있으면 중단한다. 변경 내역은 보존하고 원인을 확인한다.
2. 프로젝트에서 `git rev-parse HEAD origin/main`의 두 값과 `docker compose config --services`의 `rag-refresh`를 확인한다. Git 동기화만으로 실행 이미지나 Pages 화면이 바뀌지는 않는다.
3. 최신 Compose로 앱과 수집기를 함께 관리할 때는 아래 표준 배포 명령을 쓴다. 기존 별도 수집기가 orphan으로 표시되면 **`--remove-orphans`를 쓰지 않는다.** 전환 후 실행 중인 수집기와 새 작업 기록을 확인한다.
4. 기존 서버 전용 `release.sh`는 임시 패치로 앱만 교체하는 복구용이다. `pages.sh`는 같은 화면을 Cloudflare에 올리는 별도 작업이다. 마지막 Pages 실행은 인증 단계에서 멈췄다. 인증된 계정에서만 실행하고 토큰은 Git이나 채팅에 남기지 않는다.

### 최신 저장소 기준

운영 환경 변수와 백업 상태를 [배포 안내](../README.md)에서 먼저 확인한다. 기존 프로젝트 이름, 볼륨, HTTPS 프로필과 환경 파일을 유지한다.

```bash
docker compose up -d --build --wait app rag-refresh
docker compose ps -a app rag-refresh
docker compose logs --tail 100 rag-refresh
```

수집기에는 별도 상태 검사가 없으므로 위 명령이 성공해도 2절의 작업 기록을 확인한다. 긴급 단일 회차가 필요할 때는 다음처럼 실행한다. 자동 작업과 같은 23시간 조건이 적용된다.

```bash
docker compose exec -T rag-refresh python -m app.rag_refresh --once
```

Cloudflare Pages를 쓰면 인증된 최신 체크아웃에서 [프런트엔드 배포 절차](../frontend/README.md)를 따른다.

```bash
cd frontend
npm ci
npm run deploy
```

배포 후 실제 운영 도메인의 `/config.json`과 4절의 세 화면을 확인한다. 실패 시 마지막 정상 이미지 또는 Pages 배포로 복구하고 데이터 볼륨은 유지한다. 장애 조사 중 운영 DB에서 테스트용 데이터베이스 초기화 스크립트를 실행하지 않는다.
