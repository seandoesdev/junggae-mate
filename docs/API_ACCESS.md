# 외부 API 확보 및 이용 조건

- 대상: 중개메이트(Roomio) MVP
- 확인일: 2026-12-18
- 관련 문서: [API 조사](apis.md), [공공데이터 PRD](PRD_PUBLIC_DATA.md), [RAG 아키텍처](RAG_ARCHITECTURE.md), [내부 API 계약](API.md)

## 1. 신청과 승인 현황

공공데이터포털의 상세 페이지에서 개발·운영 단계 모두 자동승인으로 표시되는 API를 확인했다. 각 데이터셋별 활용신청이 필요하며, 승인 후 인증키 반영 여부는 실제 호출로 점검한다.

| 데이터/API | 개발 단계 이용 조건 | MVP 적용 |
|---|---|---|
| [아파트 매매 실거래가 상세 (15126468)](https://www.data.go.kr/data/15126468/openapi.do) | 무료·자동승인 | 필수, 현재 코드 사용 |
| [아파트 전월세 실거래가 (15126474)](https://www.data.go.kr/data/15126474/openapi.do) | 무료·자동승인 | 필수 |
| [공동주택 단지 목록 (15057332)](https://www.data.go.kr/data/15057332/openapi.do) | 무료·자동승인 | K-apt 단지코드 매칭 |
| [공동주택 기본정보 (15058453)](https://www.data.go.kr/data/15058453/openapi.do) | 무료·자동승인 | 필수 |
| [건축HUB 건축물대장 (15134735)](https://www.data.go.kr/data/15134735/openapi.do) | 무료·자동승인 | 필수 |
| [TAGO 지하철정보 (15098554)](https://www.data.go.kr/data/15098554/openapi.do) | 무료·자동승인 | 역·노선 정보 |
| [도로명주소 검색 (15057017)](https://www.data.go.kr/data/15057017/openapi.do) | 무료·신청 즉시 이용, 별도 승인키 | 주소 정규화 |
| [법제처 현행법령 본문 (15057358)](https://www.data.go.kr/data/15057358/openapi.do) | 포털은 자동승인 표기, 실제 LINK 제공기관에서 공동활용 신청 및 승인 확인 | 공식 문서·법령 MCP 병행 검토 |
| [VWorld WMS/WFS (15058805)](https://www.data.go.kr/data/15058805/openapi.do) | 포털은 자동승인 표기, VWorld 개발키 발급 및 운영키 별도 심사 | 선택 지도 레이어 |
| [NAVER API HUB 뉴스 검색](https://guide.ncloud-docs.com/docs/apihub-overview) | NCP에서 앱 등록 후 이용, RAG 이용권한 별도 확인 | 관련 뉴스 링크 표시만 검토 |
| [아주LLM](https://ajoullm.ajou.ac.kr/) | 학내 계정 이용 대상 확인, 외부 앱용 API 발급 조건 미확인 | 지정 LLM 제공 경로, API 계약 확인 후 연동 |
| 현재 매물·호가 | 전국 활성 매물을 일반 개발자에게 제공하는 공개 API 미확인, 제휴·권한 확보 필요 | 사무소 등록 매물, 허용된 CSV 적재는 후속 구현 |

## 2. 먼저 확보할 사항

- 공공데이터포털에서 실제 사용 중인 5개 데이터셋 및 단지 목록을 각각 신청하고 `DATA_GO_KR_SERVICE_KEY`를 사용한다. 매매 실거래가는 신고된 과거 거래에 해당한다.
- 도로명주소 검색과 좌표제공 API는 별도 승인키를 요구한다. 좌표 API가 필요한 경우 해당 키와 연동 방식을 별도로 확정한다.
- 법령 REST API는 [법제처 공동활용 이용안내](https://open.law.go.kr/LSO/information/guide.do)에 따라 신청 결과를 확인하고 `LAW_GO_KR_OC`를 설정한다. 운영 신청에는 활용사례 등록 절차가 있다. 공식 안내에서 승인 완료 시각은 보장하지 않는다.
- VWorld는 개발키로 개발·학습을 진행하고 실제 운영 서비스에 사용하는 경우 운영키 심사를 준비한다. 개발과 운영의 차이는 [공간정보산업진흥원 교육자료](https://www.spacein.kr/data/bbs/279/%5B3_4%EC%B0%A8%EC%8B%9C%5D_%EB%B8%8C%EC%9D%B4%EC%9B%94%EB%93%9C%EC%84%9C%EB%B9%84%EC%8A%A4%ED%99%9C%EC%9A%A9%EB%B0%8F%EA%B0%9C%EB%B0%9C.pdf#page=16)를 참고한다. 현재 앱의 기본 지도는 네이버 Dynamic Map이며 인증 실패 시 OpenStreetMap으로 전환한다.
- 네이버 뉴스의 신규 신청은 2026-07-31부터 NAVER API HUB로 이관됐다. [이관 공지](https://developers.naver.com/notice/article/32530), [HUB 앱 등록](https://guide.ncloud-docs.com/docs/apihub-application). 검색 결과의 AI 입력·가공·장기 보관 권한을 확인하기 전에는 RAG에 적재하지 않는다.
- 현재 매물은 중개사가 직접 등록한다. 권한을 확보한 CSV의 적재 기능은 후속 구현하며, 민간 매물 공급처와 계약은 제품화 단계에서 검토한다. 과거 실거래가를 현재 호가나 거래 가능 상태로 표시하지 않는다.

## 3. 법제처 공식 MCP 활용

법제처의 [OPEN LAW MCP 연결 가이드](https://open.law.go.kr/LSO/mcp/mcpConnectGuide.do)는 `https://www.law.go.kr/lawmcp`를 별도 로그인 및 인증키 없이 이용 가능한 읽기 전용 서버로 안내한다.

- 법령명·조문 검색, 조문 원문, 기준일별 법령, 개정 이력, 인용 검증을 활용할 수 있다.
- 기존 RAG의 공식 근거 검증을 보완하는 선택 연동으로 검토한다. 사용자 질문 중 개인정보를 제외하고 출처·시행일과 원문을 확인한다.
- REST API 승인 대기 중에는 공식 문서 수동 등록과 MCP를 병행할 수 있다. 앱 서버의 MCP 연결과 호출 제한은 실제 연동 시 검증한다.

## 4. 아주LLM API 채택 결정

MVP의 생성 모델 제공 경로는 아주LLM API로 정한다. OpenAI 직접 API는 생성과 임베딩 모두 사용하지 않는다. 임베딩은 현재 로컬 해싱 구현으로 시작하고 검색 품질 평가 후 로컬 BGE-M3를 검토한다.

아주대학교의 [생성형 AI 구독권 안내](https://www.ajou.ac.kr/gs/community/notice.do?articleNo=369657&mode=view)는 학내 구성원의 웹 기반 서비스 이용과 크레딧을 안내한다. 외부 FastAPI 애플리케이션에서 호출할 수 있는 API 주소, 발급 방식, 인증 헤더, 모델 ID, 호출 한도 및 서비스 이용 범위는 공개 안내에서 확인되지 않았다. 문의처는 `ajoullm@ajou.ac.kr`이다.

연동 전에 확인할 사항은 다음과 같다.

- 외부 애플리케이션용 API의 발급 가능 여부와 학내 계정·크레딧 적용 범위
- 공식 Base URL, 인증 방식, 지원 모델 ID, 요청·응답 형식 및 오류 코드
- 과제·시연 및 상용 중개 업무에서의 허용 범위, 데이터 처리·보관 조건
- 서버 어댑터 구현과 스모크 테스트, 근거 검증·권한 필터 회귀 테스트

현재 코드에는 선택적 Anthropic 어댑터와 규칙 기반 작성기가 구현돼 있다. 아주LLM 연동은 공식 계약을 확보한 다음 구현할 작업이다. 그전에는 `LLM_PROVIDER=none`으로 규칙 기반 작성기를 실행하며, OpenAI나 Anthropic에 직접 요청하는 경로를 MVP 운영 설정에 포함하지 않는다.

## 5. MVP 착수 순서

1. 자동승인 공공데이터를 신청하고 서버의 인증 응답을 검증한다.
2. 사무소 등록 매물과 실거래·단지·건축물 근거를 연결한다.
3. 공식 법령·정책 문서를 등록하고 법제처 MCP를 선택적으로 검증한다.
4. 아주LLM API의 공식 연동 사양과 사용권한을 확인한 후 생성 기능을 연결한다.
5. 모든 데이터의 출처와 기준일, 근거 부족 시 표시, 중개사 승인 흐름을 확인한다.

이 문서의 승인 상태는 공식 제공처 안내를 조회한 결과이며, 프로젝트의 실제 키 발급 및 각 API 호출 성공을 확인한 상태는 아니다.
