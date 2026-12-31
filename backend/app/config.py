import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "postgresql://mate:mate@db:5432/mate")
    jwt_secret: str = os.getenv("JWT_SECRET", "dev-only-change-me")
    jwt_ttl_minutes: int = int(os.getenv("JWT_TTL_MINUTES", "480"))
    # factchat(아주LLM) | anthropic | none. none이면 규칙 기반(template) 초안 생성기를 사용한다.
    # 값을 비우면 none이다 — API 키만 있다고 외부 LLM을 자동으로 켜지 않는다 (MVP 운영 설정은 명시적으로 고른다)
    llm_provider: str = (os.getenv("LLM_PROVIDER") or "none").strip().lower()
    llm_model: str = os.getenv("LLM_MODEL", "claude-opus-5-5")
    llm_timeout: float = float(os.getenv("LLM_TIMEOUT_SECONDS", "40"))
    # 근거만으로 사실을 적는 초안이므로 무작위성을 끈다 (같은 질문·근거면 같은 답, 물은 수치를 빠뜨리는 흔들림 감소)
    llm_temperature: float = float(os.getenv("LLM_TEMPERATURE", "0"))
    anthropic_api_key: str = os.getenv("ANTHROPIC_API_KEY", "")
    # 아주LLM(FactChat) 게이트웨이: OpenAI 호환. 예) https://factchat-cloud.mindlogic.ai/v1/gateway
    factchat_base_url: str = os.getenv("FACTCHAT_BASE_URL", "").strip().rstrip("/")
    factchat_api_key: str = os.getenv("FACTCHAT_API_KEY", "").strip()
    factchat_model: str = (os.getenv("FACTCHAT_MODEL") or "claude-sonnet-5-5").strip()
    data_go_kr_key: str = os.getenv("DATA_GO_KR_SERVICE_KEY", "")
    external_timeout: float = float(os.getenv("EXTERNAL_TIMEOUT_SECONDS", "8"))
    raw_dir: Path = Path(os.getenv("RAW_DOCS_DIR", "/data/raw"))
    static_dir: Path = Path(os.getenv("STATIC_DIR", str(Path(__file__).resolve().parents[2])))
    seed_on_start: bool = os.getenv("SEED_ON_START", "1") == "1"
    # 회원가입(새 사무소 만들기)을 받을지. 0이면 기존 계정만 로그인
    signup_enabled: bool = os.getenv("SIGNUP_ENABLED", "1") == "1"
    # 근거 게이트: 이 점수 미만이면 근거로 쓰지 않는다
    min_evidence_score: float = float(os.getenv("MIN_EVIDENCE_SCORE", "0.12"))
    # 화면을 다른 곳(예: Cloudflare)에서 내려줄 때 API를 부를 수 있는 화면 주소. 쉼표로 여러 개, 끝의 /는 무시
    cors_origins: list[str] = field(default_factory=lambda: [
        o.strip().rstrip("/") for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()])
    # 미리보기 배포처럼 주소가 바뀌는 화면용 정규식 (예: ^https://[a-z0-9-]+-junggae-mate\.example\.workers\.dev$)
    cors_origin_regex: str | None = os.getenv("CORS_ORIGIN_REGEX") or None
    # 고객 공유 링크(/r/{token})에 쓸 API 서버의 공개 주소. 비우면 요청 주소를 쓴다 (프록시 뒤라면 https 주소를 적는다)
    public_base_url: str = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
    # 네이버 클라우드 Maps 애플리케이션의 Client ID. 화면의 지도 스크립트(ncpKeyId)에 그대로 실리는 공개 값이다.
    # 짝인 NAVER_CLIENT_SECRET은 서버 전용 REST API(지오코딩 등)용이라 화면에 내보내지 않는다
    naver_client_id: str = os.getenv("NAVER_CLIENT_ID", "").strip()
    # 법제처 공식 법령 MCP (인증키 없음, 읽기 전용). 정책·법령 질문에 현행 조문을 근거로 붙인다 (law_mcp.py)
    law_mcp_enabled: bool = os.getenv("LAW_MCP_ENABLED", "1") == "1"
    law_mcp_url: str = os.getenv("LAW_MCP_URL", "https://www.law.go.kr/lawmcp").strip()
    # 연락처·출입 정보 암호화 키 (Fernet). 비우면 JWT_SECRET에서 파생한 키를 쓴다 (vault.py)
    data_encryption_key: str = os.getenv("DATA_ENCRYPTION_KEY", "").strip()
    # DB 연결 풀. 연결을 못 받으면 이 시간(초) 뒤 503으로 끝낸다 (기본 30초 대기는 화면이 멈춘 것처럼 보인다)
    db_pool_max: int = int(os.getenv("DB_POOL_MAX", "20"))
    db_pool_timeout: float = float(os.getenv("DB_POOL_TIMEOUT_SECONDS", "10"))
    # 외부 LLM을 부르는 요청(질문·고객 자료)의 동시 실행 수. 답변을 기다리는 동안 DB 연결을 쥐고 있으므로
    # 풀보다 작게 두어 로그인·목록 같은 다른 요청이 늘 연결을 받게 한다. 자리가 안 나면 대기 후 503
    llm_max_concurrent: int = int(os.getenv("LLM_MAX_CONCURRENT", "6"))
    llm_queue_wait: float = float(os.getenv("LLM_QUEUE_WAIT_SECONDS", "20"))
    # 관리자 문서 업로드 최대 크기(MB). nginx를 거치지 않고 8000번으로 바로 올려도 적용된다
    upload_max_mb: int = int(os.getenv("UPLOAD_MAX_MB", "20"))
    # 모든 사무소에 보이는 공용 문서(scope=public)를 올릴 수 있는 운영 사무소 id. 회원가입으로 생긴 사무소의
    # 관리자가 다른 사무소의 근거를 오염시키지 못하게 한다 (시드의 첫 사무소가 1)
    platform_tenant_id: int = int(os.getenv("PLATFORM_TENANT_ID", "1"))
    # 로그인 실패 제한: 같은 IP·이메일로 이 횟수만큼 틀리면 잠시 막는다
    login_max_failures: int = int(os.getenv("LOGIN_MAX_FAILURES", "8"))
    login_lock_seconds: int = int(os.getenv("LOGIN_LOCK_SECONDS", "600"))
    # production이면 위험한 설정(기본 JWT 비밀값, 암호화 키 없음, 시연 데이터 켬, demo1234 계정)으로는 시작하지 않는다
    app_env: str = (os.getenv("APP_ENV") or "development").strip().lower()


settings = Settings()
