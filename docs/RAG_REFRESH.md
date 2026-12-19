# 공용 RAG 자동 갱신

저장소 루트에서 기존 배포의 프로젝트 이름과 환경 파일을 유지한다. 운영 환경은 README의 운영 설정을 먼저 적용한다.

```sh
docker compose -f docker-compose.yml -f docker-compose.rag.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.rag.yml logs --tail 100 rag-refresh
```

앱의 상태 검사가 통과하면 즉시 시작한다. 이후에도 배포 명령에 두 파일을 함께 지정한다.
작업을 중지하려면 같은 명령에서 logs 이하를 stop rag-refresh로 바꾼다.
워커가 정지된 동안 1회 점검은 다음 명령으로 한다.

```sh
docker compose exec app python -m app.rag_refresh --once
docker compose exec db psql -U mate -d mate -c "SELECT kind,status,detail,finished_at FROM ingest_jobs WHERE kind LIKE 'refresh:%' ORDER BY id DESC LIMIT 15"
```

- 매 회차 종료 3시간 뒤 [정책뉴스](https://www.korea.kr/news/policyNewsList.do)와 [부처 브리핑](https://www.korea.kr/briefing/policyBriefingList.do)의 첫 목록을 다시 확인한다. 부동산 관련 키워드, 공공누리 제1유형, 200자 이상 본문을 요구한다. 기사와 정책을 별도 유형으로 저장한다. 민간 기사, 첨부파일, 과거 전체 목록은 대상에서 제외된다. 게시가 몰리거나 중단된 기간에는 누락될 수 있다.
- LAW_MCP_ENABLED=1이면 법제처 MCP로 임대차, 중개, 거래신고 등 8개 질문의 조문과 시행 예정 개정을 조회한다. 성공 후 23시간 동안 건너뛴다. 일부 실패는 다음 회차에 재시도한다. 조회 건수는 중복을 포함한다. 전체 법령 동기화가 아니며 과거 근거가 자동 폐기되지 않는다. 법률 판단 전 현행 조문과 시행일을 원문에서 확인한다.
- 동일 본문은 기존 해시로 중복 저장을 방지한다. 공용 문서로 모든 사무소에 노출된다. 고객 정보와 상담 기록은 수집기에 전달하지 않는다.
- refresh:news, refresh:policy, refresh:law의 실패와 장기 미갱신을 점검한다. 신규 0건은 키워드·이용 조건 불일치나 기존 문서일 수 있다. 목록 구조 변경으로 게시일과 링크를 전혀 찾지 못하면 실패 처리한다. 동시 실행은 PostgreSQL 세션 잠금으로 제한한다.
