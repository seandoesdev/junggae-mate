"""API 통합 테스트 (실제 PostgreSQL + pgvector, 테스트 전용 DB). 실행: docker compose run --rm app python -m pytest -q"""
import re
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import llm, rag
from app.chunking import chunk_document
from app.db import tx
from app.main import app


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


def test_public_config_exposes_naver_client_id_but_never_secret(client):
    """지도 스크립트에 실을 Client ID는 로그인 없이 알려 주고, Client Secret은 어떤 공개 응답에도 넣지 않는다"""
    for path in ("/api/public-config", "/config.json"):
        res = client.get(path)
        assert res.status_code == 200, res.text
        assert res.json()["naverMapClientId"] == "test-naver-client-id"
        assert res.headers["cache-control"] == "no-store"
        assert "test-naver-secret-must-not-leak" not in res.text


def test_cors_allows_configured_frontend_origins_only(client):
    """화면을 Cloudflare 등 다른 주소에서 내려줄 때: 허용한 화면만 API를 부를 수 있다 (Bearer 헤더, 쿠키 없음)"""
    origin = "https://app.example.test"
    pre = client.options("/api/listings", headers={
        "Origin": origin, "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization, content-type"})
    assert pre.status_code == 200, pre.text
    assert pre.headers["access-control-allow-origin"] == origin
    assert {"authorization", "content-type"} <= {h.strip().lower() for h in pre.headers["access-control-allow-headers"].split(",")}
    assert "access-control-allow-credentials" not in pre.headers

    got = client.get("/api/health", headers={"Origin": origin})
    assert got.headers["access-control-allow-origin"] == origin
    assert "x-request-id" in got.headers["access-control-expose-headers"].lower()
    # 끝의 /를 붙여 적어도 같은 주소로 본다
    assert client.get("/api/health", headers={"Origin": "https://admin.example.test"}).headers[
        "access-control-allow-origin"] == "https://admin.example.test"
    # 미리보기 배포 주소는 정규식으로 허용
    preview = "https://feature-x.preview.example.test"
    assert client.get("/api/health", headers={"Origin": preview}).headers["access-control-allow-origin"] == preview
    # 그 밖의 주소에는 허용 헤더를 주지 않는다
    assert "access-control-allow-origin" not in client.get("/api/health", headers={"Origin": "https://evil.example"}).headers
    bad = client.options("/api/listings", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert bad.status_code == 400


def test_cors_headers_on_error_responses(client):
    """401 같은 오류 응답에도 CORS 헤더가 붙어야 화면이 '다시 로그인' 같은 실제 오류를 읽을 수 있다"""
    r = client.get("/api/me", headers={"Origin": "https://app.example.test"})
    assert r.status_code == 401
    assert r.headers["access-control-allow-origin"] == "https://app.example.test"


def test_signup_creates_isolated_office_admin(client):
    """회원가입 = 새 사무소 + 그 관리자. 바로 로그인 상태가 되고, 다른 사무소의 자료는 보이지 않는다"""
    r = client.post("/api/auth/signup", json={
        "office_name": " 새봄공인중개사사무소 ", "name": "최새봄", "email": " Spring@New.test ", "password": "spring-1234"})
    assert r.status_code == 201, r.text
    body = r.json()
    u = body["user"]
    assert (u["role"], u["email"], u["tenant_name"], u["name"]) == ("admin", "spring@new.test", "새봄공인중개사사무소", "최새봄")
    h = {"Authorization": f"Bearer {body['access_token']}"}
    assert client.get("/api/me", headers=h).json()["tenant_name"] == "새봄공인중개사사무소"
    assert client.get("/api/customers", headers=h).json() == []      # 시드 사무소의 고객이 보이지 않는다
    assert client.post("/api/auth/login", json={"email": "spring@new.test", "password": "spring-1234"}).status_code == 200

    # 같은 이메일(대소문자 무관)은 다시 가입할 수 없다
    dup = client.post("/api/auth/signup", json={
        "office_name": "다른사무소", "name": "누구", "email": "SPRING@new.test", "password": "another-1234"})
    assert dup.status_code == 409
    # 비밀번호 8자 미만, 이메일 형식 오류, 빈 사무소 이름은 받지 않는다
    for bad in ({"password": "short"}, {"email": "not-an-email"}, {"office_name": "  "}):
        payload = {"office_name": "검증사무소", "name": "검증", "email": "check@new.test", "password": "check-1234", **bad}
        assert client.post("/api/auth/signup", json=payload).status_code == 422, bad


def _login(client, email):
    r = client.post("/api/auth/login", json={"email": email, "password": "demo1234"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="session")
def kim(client):
    return _login(client, "agent@hanul.test")


@pytest.fixture(scope="session")
def park(client):
    return _login(client, "park@hanul.test")


@pytest.fixture(scope="session")
def lee(client):
    return _login(client, "lee@hanul.test")


@pytest.fixture(scope="session")
def admin(client):
    return _login(client, "admin@hanul.test")


@pytest.fixture(scope="session")
def other(client):
    return _login(client, "agent@other.test")


@pytest.fixture(scope="session")
def L(client, kim):
    """라벨 → 매물 id"""
    return {l["label"]: l["id"] for l in client.get("/api/listings", headers=kim).json()["items"]}


@pytest.fixture(scope="session")
def C(client, kim):
    """고객 이름 → id"""
    return {c["name"]: c["id"] for c in client.get("/api/customers", headers=kim).json()}


def _deal(client, h, listing_id, customer_name):
    return next(d for d in client.get(f"/api/listings/{listing_id}", headers=h).json()["deals"] if d["customer_name"] == customer_name)


def _tokens(text):
    return re.findall(r"\[([cltrkbs]\d+)\]", text)


# ---------- 인증·격리 ----------

def test_health_and_auth(client):
    assert client.get("/api/health").json()["vector"] == "ok"
    assert client.post("/api/auth/login", json={"email": "agent@hanul.test", "password": "x"}).status_code == 401
    r = client.get("/api/listings")
    assert r.status_code == 401 and r.headers.get("X-Request-ID")


def test_tenant_isolation(client, other, L, C):
    assert client.get(f"/api/listings/{L['A']}", headers=other).status_code == 404
    assert client.get(f"/api/customers/{C['김하늘']}", headers=other).status_code == 404
    assert client.post(f"/api/customers/{C['김하늘']}/reports", headers=other, json={"kind": "compare"}).status_code == 404
    assert all(c["name"] != "김하늘" for c in client.get("/api/customers", headers=other).json())


def test_library_respects_acl(client, kim, other):
    mine = client.get("/api/evidence/search", params={"q": "내부 수수료 기준"}, headers=kim).json()["items"]
    assert all("연희" not in e["title"] for e in mine)
    theirs = client.get("/api/evidence/search", params={"q": "내부 수수료 기준"}, headers=other).json()["items"]
    assert any("연희" in e["title"] for e in theirs)


# ---------- 매물·지도 ----------

def test_listing_stage_and_scope(client, kim, park):
    items = {l["label"]: l for l in client.get("/api/listings", headers=kim).json()["items"]}
    assert len(items) == 16
    assert (items["A"]["stage"], items["A"]["active_deals"]) == ("nego", 2)
    assert items["G"]["stage"] == "contract" and items["L"]["stage"] == "done" and items["E"]["stage"] == "available"
    assert items["A"]["agent_name"] == "김선용" and items["A"]["mine"] and not items["D"]["mine"]
    mine = {l["label"] for l in client.get("/api/listings", params={"mine": "true"}, headers=kim).json()["items"]}
    assert mine == {"A", "B", "C", "E", "G", "J", "O"}
    assert {l["label"] for l in client.get("/api/listings", params={"mine": "true"}, headers=park).json()["items"]} == {"D", "F", "K", "M"}


def test_listing_checks_use_documents(client, kim, L):
    a = client.get(f"/api/listings/{L['A']}", headers=kim).json()
    checks = {c["key"]: c for c in a["checks"]}
    assert len(a["deals"]) == 2 and a["trade_reference"]["count"] == 4
    assert checks["registry"]["sources"] and any(s["type"] == "law" for s in checks["registry"]["sources"])
    assert "마포초" in checks["school"]["text"] and checks["school"]["sources"][0]["type"] == "office"
    assert checks["first_home_conflict"]["level"] == "warn"
    assert {s["type"] for s in checks["first_home_conflict"]["sources"]} == {"policy", "news"}
    assert "report" not in checks  # 협의 단계에서는 거래 신고 항목 없음

    g = {c["key"]: c for c in client.get(f"/api/listings/{L['G']}", headers=kim).json()["checks"]}
    assert g["report"]["level"] == "urgent" and "30일" in g["report"]["sources"][0]["snippet"]
    c = {c["key"]: c for c in client.get(f"/api/listings/{L['C']}", headers=kim).json()["checks"]}
    assert c["school"]["level"] == "warn" and c["school"]["sources"] == []
    d = {c["key"]: c for c in client.get(f"/api/listings/{L['D']}", headers=kim).json()["checks"]}
    assert "초과" in d["first_home"]["text"] and "first_home_conflict" not in d

    r = client.put(f"/api/listings/{L['A']}/checks/registry", headers=kim, json={"checked": True})
    assert r.json()["checked"] and r.json()["checked_by"] == "김선용"
    assert client.put(f"/api/listings/{L['A']}/checks/nope", headers=kim, json={"checked": True}).status_code == 404


def test_listing_register_edit_close_permissions(client, kim, park, admin):
    body = {"title": "망원한강 59", "complex_name": "망원한강", "address": "서울 마포구 망원로 1", "district": "마포구",
            "price": 79000, "area_m2": 59.5, "lat": 37.556, "lng": 126.905, "station": "망원역", "station_walk_min": 6}
    assert client.post("/api/listings", headers=kim, json={**body, "lat": 10}).status_code == 422
    new = client.post("/api/listings", headers=kim, json=body).json()
    assert new["mine"] and new["stage"] == "available" and new["label"] == "Q"
    assert client.put(f"/api/listings/{new['id']}", headers=park, json=body).status_code == 403
    upd = client.put(f"/api/listings/{new['id']}", headers=admin, json={**body, "price": 77000}).json()
    assert [h["price"] for h in upd["price_history"]] == [79000, 77000]
    assert client.post(f"/api/listings/{new['id']}/close", headers=kim).json()["status"] == "closed"
    assert client.get(f"/api/listings/{new['id']}", headers=kim).status_code == 404


# ---------- 고객 ----------

def test_customers(client, kim, park, C):
    assert len(client.get("/api/customers", headers=kim).json()) == 9
    assert {c["name"] for c in client.get("/api/customers", params={"mine": "true"}, headers=park).json()} == {"최유나", "오지훈", "정다은"}
    d = client.get(f"/api/customers/{C['김하늘']}", headers=kim).json()
    assert d["customer"]["top_stage"] == "nego" and d["customer"]["first_home"]
    assert {x["listing"]["label"] for x in d["deals"]} == {"A", "B", "E"}
    assert d["activities"]
    m = {l["label"] for l in client.get(f"/api/customers/{C['김하늘']}/matches", headers=kim).json()["items"]}
    assert m == {"A", "B", "C", "G", "H"}  # 거래 완료(L)·조건 밖 매물 제외, 동료 매물(H) 포함

    new = client.post("/api/customers", headers=kim, json={"name": "테스트고객", "budget_max": 30000, "area_min": 59,
                                                           "district": "마포구", "preferences": [" 공원 ", ""]}).json()
    assert new["agent_name"] == "김선용" and new["preferences"] == ["공원"]
    r = client.put(f"/api/customers/{new['id']}", headers=kim, json={"name": "테스트고객", "budget_max": 30000, "area_min": 59,
                                                                      "district": "마포구"}).json()
    assert any("만족하는 매물이 없습니다" in w for w in r["warnings"])
    assert client.post(f"/api/customers/{new['id']}/activities", headers=kim, json={"text": "전화 상담"}).status_code == 201


# ---------- 거래 ----------

def test_deal_flow_and_permissions(client, kim, lee, C, L):
    d = client.post("/api/deals", headers=kim, json={"listing_id": L["C"], "customer_id": C["윤채원"]})
    assert d.status_code == 201 and d.json()["stage"] == "intro" and d.json()["agent_name"] == "김선용"
    assert client.post("/api/deals", headers=kim, json={"listing_id": L["C"], "customer_id": C["윤채원"]}).status_code == 409

    deal = _deal(client, kim, L["A"], "김하늘")
    assert client.post(f"/api/deals/{deal['id']}/stage", headers=lee, json={"stage": "contract"}).status_code == 403
    assert client.post(f"/api/deals/{deal['id']}/stage", headers=kim, json={"stage": "dropped"}).status_code == 422
    r = client.post(f"/api/deals/{deal['id']}/stage", headers=kim, json={"stage": "contract"}).json()
    assert r["deal"]["stage"] == "contract" and r["deal"]["days_in_stage"] == 0
    assert r["warnings"] and "1건" in r["warnings"][0]  # 같은 매물의 박서준 거래는 자동 무산하지 않음
    a = client.get(f"/api/listings/{L['A']}", headers=kim).json()
    assert a["listing"]["stage"] == "contract" and any(c["key"] == "report" for c in a["checks"])
    acts = client.get(f"/api/customers/{C['김하늘']}", headers=kim).json()["activities"]
    assert "협의→계약" in acts[0]["text"]
    assert any(x["stage"] == "contract" for x in client.get("/api/deals", params={"mine": "true"}, headers=kim).json())


# ---------- 고객 자료 ----------

def test_compare_report_lifecycle(client, kim, park, C):
    r = client.post(f"/api/customers/{C['김하늘']}/reports", headers=kim, json={"kind": "compare"})
    assert r.status_code == 201, r.text
    rep = r.json()
    assert rep["state"] == "draft" and rep["version"] == "0.1" and rep["title"] == "매물 비교표"
    assert {l["label"] for l in rep["listings"]} == {"A", "B"}  # 무산된 E 제외
    ids = {s["id"] for s in rep["sources"]}
    used = set(_tokens(rep["opinion"] + " ".join(rep["to_check"])))
    assert used and used <= ids  # 본문의 모든 출처 표시는 실제 출처에 연결
    assert {i[0] for i in ids} >= {"l", "t", "c"}
    assert "마포초" in rep["opinion"] and "생애최초" in rep["opinion"]
    assert "AI" not in rep["opinion"] and "확인 불가" not in rep["opinion"]
    assert any("시행 이후" in t for t in rep["to_check"]) and any("방문해서 확인" in t for t in rep["to_check"])

    rid = rep["id"]
    assert client.get(f"/api/reports/{rid}/export", headers=kim).status_code == 409
    edited = client.put(f"/api/reports/{rid}", headers=kim, json={"opinion": rep["opinion"] + " 주말 방문을 권해 드립니다."}).json()
    assert edited["version"] == "0.2" and edited["opinion"].endswith("권해 드립니다.")
    assert client.post(f"/api/reports/{rid}/approve", headers=kim, json={"confirm": True}).status_code == 409
    assert client.post(f"/api/reports/{rid}/review", headers=kim).json()["state"] == "review"
    assert client.post(f"/api/reports/{rid}/approve", headers=park, json={"confirm": True}).status_code == 403
    ok = client.post(f"/api/reports/{rid}/approve", headers=kim, json={"confirm": True}).json()
    assert ok["state"] == "approved" and ok["version"] == "1.0" and ok["approved_by"] == "김선용"
    assert client.put(f"/api/reports/{rid}", headers=kim, json={"opinion": "변경"}).status_code == 409

    html = client.get(f"/api/reports/{rid}/export", headers=kim)
    assert html.status_code == 200 and "<sup>1)</sup>" in html.text and "주말 방문" in html.text

    shared = client.post(f"/api/reports/{rid}/share", headers=kim).json()
    assert shared["state"] == "shared" and shared["share"]["views"] == 0
    token = shared["share"]["url"].rsplit("/", 1)[1]
    pub = client.get(f"/r/{token}")
    assert pub.status_code == 200 and "김하늘 고객님께" in pub.text and "print()" not in pub.text
    again = client.get(f"/api/reports/{rid}", headers=kim).json()
    assert again["share"]["views"] == 1
    assert "링크를 열람" in client.get(f"/api/customers/{C['김하늘']}", headers=kim).json()["activities"][0]["text"]
    with tx() as conn:
        conn.execute("UPDATE reports SET share_expires_at = now() - interval '1 minute' WHERE id = %s", (rid,))
    assert client.get(f"/r/{token}").status_code == 404
    assert client.get("/r/not-a-token").status_code == 404


def test_answer_report_and_quote(client, kim, C):
    r = client.post(f"/api/customers/{C['김하늘']}/reports", headers=kim,
                    json={"kind": "answer", "question": "마포구 아파트를 사면 생애최초 주택 구입 지원을 받을 수 있나요?"}).json()
    assert r["kind"] == "answer" and r["gate"]["status"] == "conflict"
    assert "공식" in r["opinion"] and any("시행 이후" in t for t in r["to_check"])
    assert any(s["type"] == "news" and s["state"] == "conflict" for s in r["sources"])
    assert set(_tokens(r["opinion"])) <= {s["id"] for s in r["sources"]}

    hit = client.get("/api/evidence/search", params={"q": "학구도 배정", "type": "office"}, headers=kim).json()["items"][0]
    q = client.post(f"/api/customers/{C['김하늘']}/reports", headers=kim,
                    json={"kind": "answer", "question": "배정 학교가 어디인가요?", "quote_id": hit["id"]}).json()
    assert _tokens(q["opinion"])[0] == hit["id"]
    assert client.post(f"/api/customers/{C['김하늘']}/reports", headers=kim,
                       json={"kind": "answer", "question": "x", "quote_id": "c999999"}).status_code == 404
    assert client.post(f"/api/customers/{C['김하늘']}/reports", headers=kim, json={"kind": "answer"}).status_code == 422


def test_compare_needs_linked_listings(client, kim):
    new = client.post("/api/customers", headers=kim, json={"name": "빈고객"}).json()
    r = client.post(f"/api/customers/{new['id']}/reports", headers=kim, json={"kind": "compare"})
    assert r.status_code == 422 and "연결" in r.json()["detail"]


# ---------- 자료실 ----------

def test_library(client, kim):
    docs = client.get("/api/documents", headers=kim).json()
    assert all(d["first_chunk"] for d in docs)
    keys = [(d["indexed_at"], d["id"]) for d in docs]
    assert keys == sorted(keys, reverse=True)  # 최근 적재순
    assert not any(d["public_source"] for d in docs if d["title"].startswith("[샘플]") or d["type"] == "office")
    assert {d["type"] for d in client.get("/api/documents", params={"type": "news"}, headers=kim).json()} == {"news"}
    news = client.get("/api/evidence/search", params={"q": "생애최초 시행", "type": "news"}, headers=kim).json()["items"]
    assert news and all(e["type"] == "news" and e["note"] for e in news)
    one = client.get(f"/api/evidence/{docs[0]['first_chunk']}", headers=kim).json()
    assert one["kind"] == "chunk" and one["snippet"]


def test_korean_particles():
    from app.drafting import josa
    cases = [("시행일", "이가", "시행일이"), ("2026-10-15", "으로", "2026-10-15로"), ("7.5억", "으로", "7.5억으로"),
             ("'조용한 주거지'", "은는", "'조용한 주거지'는"), ("'공원'", "은는", "'공원'은"), ("서울", "으로", "서울로"),
             ("2026-10-10", "으로", "2026-10-10으로")]
    assert [josa(w, p) for w, p, _ in cases] == [e for _, _, e in cases]


def test_gate_and_chunking_units():
    assert rag.evidence_gate([], as_of=date(2026, 10, 29), policy_question=True)["status"] == "insufficient"
    news = {"id": 1, "document_id": 1, "source_type": "news", "title": "t", "publisher": "p", "published_at": date(2026, 10, 1),
            "effective_date": None, "location": "x", "text": "y", "url": None, "facts": {}, "score": 0.5}
    g = rag.evidence_gate([news], as_of=date(2026, 10, 29), policy_question=True)
    assert g["status"] == "insufficient" and g["evidence"]["c1"]["state"] == "warning"
    assert [c.location for c in chunk_document("제3조(신고) 본문 하나.\n제4조(금지) 본문 둘.", "law")] == ["제3조(신고)", "제4조(금지)"]


# ---------- 장애 강등·관리 ----------

def test_llm_outage_only_stops_reports(client, kim, C, monkeypatch):
    monkeypatch.setattr(llm, "is_enabled", lambda: True)

    def boom(*_a, **_k):
        raise llm.LLMUnavailable("테스트 장애")

    monkeypatch.setattr(llm, "generate_claims", boom)
    r = client.post(f"/api/customers/{C['김하늘']}/reports", headers=kim, json={"kind": "compare"})
    assert r.status_code == 503
    assert client.get("/api/listings", headers=kim).status_code == 200
    assert client.get("/api/evidence/search", params={"q": "생애최초"}, headers=kim).status_code == 200


def test_admin_documents_and_audit(client, admin, kim):
    files = {"file": ("memo.txt", "# 주차 안내\n방문 고객 주차는 건물 지하 2층을 이용합니다.".encode(), "text/plain")}
    data = {"title": "방문 주차 안내", "source_type": "office", "publisher": "하늘공인중개사사무소", "published_at": "2026-10-01"}
    assert client.post("/api/admin/documents", headers=kim, files=files, data=data).status_code == 403
    assert client.post("/api/admin/documents", headers=admin, files=files, data=data).json()["job"]["status"] == "done"
    hits = client.get("/api/evidence/search", params={"q": "방문 고객 주차 지하"}, headers=kim).json()["items"]
    doc = next(e for e in hits if e["title"] == "방문 주차 안내")
    assert client.delete(f"/api/admin/documents/{doc['document_id']}", headers=admin).status_code == 200
    hits = client.get("/api/evidence/search", params={"q": "방문 고객 주차 지하"}, headers=kim).json()["items"]
    assert all(e["title"] != "방문 주차 안내" for e in hits)
    events = {e["event"] for e in client.get("/api/audit", headers=admin).json()}
    assert {"deal.stage_changed", "report.approved", "report.shared", "listing.check"} <= events
    assert client.get("/api/audit", headers=kim).status_code == 403


# ---------- 질문 검색 ----------

def test_parse_query_rules():
    from app.assistant import parse_query
    f = parse_query("마포구 8억 이하 59㎡ 초등학교 가까운 집")
    assert f["district"] == "마포구" and f["price_max"] == 80000 and f["price_min"] is None
    assert f["area_min"] < 59 < f["area_max"] and f["wants"] == ["학교"]
    f = parse_query("7~9억 25평 역세권 조용한 아파트")
    assert (f["price_min"], f["price_max"]) == (70000, 90000) and f["walk_max"] == 10
    assert 55 < f["area_min"] < 62 < f["area_max"] and "조용한" in f["wants"]
    assert parse_query("8억 5천 이상")["price_min"] == 85000
    assert parse_query("8억대 마포")["price_max"] == 89999
    assert parse_query("공덕 근처 역 5분", known_stations=["공덕역", "마포역"])["station"] == "공덕역"
    assert parse_query("생애최초로 살 수 있는 집")["first_home"] is True


def test_search_finds_listings_with_documents(client, kim, L):
    r = client.post("/api/search", headers=kim, json={"q": "마포구 8억 이하 59㎡ 학교 가까운 집"})
    assert r.status_code == 200, r.text
    res = r.json()
    labels = [l["label"] for l in res["listings"]]
    assert labels and all(l["price"] <= 80000 for l in res["listings"]) and not res["relaxed"]
    assert labels[0] in ("A", "B")  # 사무소 통학 메모에 배정 학교가 적힌 단지가 먼저
    assert {"district", "price", "area", "want:학교"} <= {c["key"] for c in res["understood"]}
    assert "마포초" in res["opinion"]
    assert set(_tokens(res["opinion"] + " ".join(res["to_check"]))) <= {s["id"] for s in res["sources"]}
    assert {s["id"][0] for s in res["sources"]} >= {"l", "c"}
    # 조건 지우기: 가격 조건을 지우면 8억 넘는 매물도 나온다
    wider = client.post("/api/search", headers=kim, json={"q": "마포구 8억 이하 59㎡ 학교 가까운 집", "drop": ["price"]}).json()
    assert any(l["price"] > 80000 for l in wider["listings"]) and "price" not in {c["key"] for c in wider["understood"]}
    # 조건을 모두 만족하는 매물이 없으면 가까운 매물
    near = client.post("/api/search", headers=kim, json={"q": "마포구 6.5억 이하 59㎡"}).json()
    assert near["relaxed"] and near["listings"] and near["listings"][0]["unmet"]
    assert "생애최초" not in near["opinion"]  # 매물만 찾는 질문에 관련 없는 정책 문장이 붙지 않는다
    assert client.post("/api/search", headers=kim, json={"q": ""}).status_code == 422


def test_search_policy_and_market_questions(client, kim):
    law = client.post("/api/search", headers=kim, json={"q": "부동산 거래 신고는 계약 후 며칠 안에 해야 하나요?"}).json()
    assert not law["listings"] and "30일" in law["opinion"]
    policy = client.post("/api/search", headers=kim, json={"q": "생애최초 지원받을 수 있는 9억 이하 아파트"}).json()
    assert policy["gate"]["status"] == "conflict" and "공식 자료인" in policy["opinion"]
    assert any("시행 이후" in t for t in policy["to_check"]) and all(l["price"] <= 90000 for l in policy["listings"])
    market = client.post("/api/search", headers=kim, json={"q": "마포구 아파트 시세 동향 어때?"}).json()
    assert any(s["id"] == "t0" for s in market["sources"])


def test_listing_notes_feed_search(client, kim, park, L):
    lid = L["H"]  # 이도현 담당 매물에도 사무소 누구나 메모를 남길 수 있다
    note = client.post(f"/api/listings/{lid}/notes", headers=kim, json={"text": "10/30 방문: 남향, 밤에 조용함"})
    assert note.status_code == 201 and note.json()["by"] == "김선용"
    assert client.get(f"/api/listings/{lid}", headers=kim).json()["notes"][0]["text"].startswith("10/30")
    res = client.post("/api/search", headers=kim, json={"q": "조용한 남향 집"}).json()
    hit = next(l for l in res["listings"] if l["id"] == lid)
    assert any("밤에 조용함" in m["text"] for m in hit["matched"])
    nid = note.json()["id"]
    assert client.delete(f"/api/listings/{lid}/notes/{nid}", headers=park).status_code == 403
    assert client.delete(f"/api/listings/{lid}/notes/{nid}", headers=kim).status_code == 200
    assert client.post(f"/api/listings/{lid}/notes", headers=kim, json={"text": ""}).status_code == 422


def test_agent_documents_feed_search(client, kim, park, other, L):
    body = {"title": "용강리버뷰 단지 확인 내용", "text": "용강리버뷰 아파트는 2026년 학구도 기준 용강초 배정 구역입니다. 단지 안 놀이터 2곳."}
    r = client.post("/api/documents", headers=kim, json=body)
    assert r.status_code == 201, r.text
    assert client.post("/api/documents", headers=kim, json=body).status_code == 409
    docs = client.get("/api/documents?type=office", headers=kim).json()
    mine = next(d for d in docs if d["id"] == r.json()["id"])
    assert mine["mine"] and mine["author"] == "김선용"
    res = client.post("/api/search", headers=kim, json={"q": "학교 가까운 아파트"}).json()
    j = next(l for l in res["listings"] if l["label"] == "J")
    assert any("용강초" in m["text"] for m in j["matched"])
    hits = client.get("/api/evidence/search", params={"q": "용강초 배정"}, headers=other).json()["items"]
    assert all("용강초" not in h["snippet"] for h in hits)  # 다른 사무소에는 보이지 않는다
    assert client.delete(f"/api/documents/{r.json()['id']}", headers=park).status_code == 403
    assert client.delete(f"/api/documents/{r.json()['id']}", headers=kim).status_code == 200


def test_listing_checks_follow_document_changes(client, kim, other, L):
    """상세의 검색 결과는 다시 쓰지만, 문서를 넣거나 지우면 바로 반영되고 다른 사무소에는 섞이지 않는다"""
    def school(headers, lid):
        return next(c for c in client.get(f"/api/listings/{lid}", headers=headers).json()["checks"] if c["key"] == "school")
    theirs = client.get("/api/listings", headers=other).json()["items"][0]["id"]
    before, theirs_before = school(kim, L["F"]), school(other, theirs)
    assert before["sources"] == [] and school(kim, L["F"]) == before
    doc = client.post("/api/documents", headers=kim, json={
        "title": "도화현대 학교 확인", "text": "도화현대 아파트는 2026년 학구도 기준 마포초 배정 구역입니다."}).json()["id"]
    added = school(kim, L["F"])
    assert "마포초" in added["text"] and added["sources"][0]["document_id"] == doc
    assert school(other, theirs) == theirs_before
    assert client.delete(f"/api/documents/{doc}", headers=kim).status_code == 200
    assert school(kim, L["F"]) == before


def test_search_review_regressions(client, kim, C):
    from app.assistant import normalize_region, parse_query
    stations, complexes = ["공덕역", "마포역", "애오개역"], ["마포한강뷰", "공덕자이", "마포한신"]
    f = parse_query("마포한강뷰 학교 가까운 집", stations, complexes)
    assert f["complex"] == "마포한강뷰" and f["station"] is None   # 단지 이름의 '마포'를 마포역으로 읽지 않는다
    assert parse_query("공덕자이 시세", stations, complexes)["station"] is None
    assert parse_query("공덕 근처 59㎡", stations, complexes)["station"] == "공덕역"
    res = client.post("/api/search", headers=kim, json={"q": "마포한강뷰 학교 가까운 집"}).json()
    assert [l["label"] for l in res["listings"]] == ["A"]
    none = client.post("/api/search", headers=kim, json={"q": "엘리베이터 신축 주차 넉넉한 집 수영장"}).json()
    assert all(l["matched"] for l in none["listings"])            # 확인 안 된 매물을 '맞는 매물'로 보여 주지 않는다
    wide = client.post("/api/search", headers=kim, json={"q": "마포구 8억 이하 집", "drop": ["district", "price"]}).json()
    assert len(wide["listings"]) >= 8                             # 조건을 모두 빼면 전체를 관련도 순으로
    rep = client.post(f"/api/customers/{C['박서준']}/reports", headers=kim,
                      json={"kind": "answer", "question": "마포구 8억 이하 59㎡ 집", "drop": ["price"]}).json()
    assert any(l["price"] > 80000 for l in rep["listings"])      # 화면에서 뺀 조건은 고객 자료에서도 빠진다
    assert normalize_region("마포구") == normalize_region("서울시 마포구") == "서울 마포구"
    assert normalize_region("서울특별시") == "서울" and normalize_region(" ") is None


# ---------- 지역 이름·Hood AI ----------

def test_place_search_outside_office_area(client, kim):
    r = client.post("/api/search", headers=kim, json={"q": "동탄 매물 보여줘"}).json()
    assert r["listing_intent"] and r["listings"] == []
    assert r["place"]["name"] == "동탄" and r["place"]["radius_m"] == 5000 and 37.1 < r["place"]["lat"] < 37.3
    assert any(c["key"] == "place" for c in r["understood"])
    assert "동탄" in r["opinion"] and "마포구" in r["opinion"]            # 없다고만 하지 않고 지금 있는 곳을 알려 준다
    near = client.post("/api/search", headers=kim, json={"q": "공덕동 매물"}).json()
    assert near["listings"] and all(l["district"] == "마포구" for l in near["listings"])
    assert client.post("/api/search", headers=kim, json={"q": "매물 보여줘"}).json()["listings"]   # 조건 없이도 목록
    gangnam = client.post("/api/search", headers=kim, json={"q": "강남구 아파트"}).json()
    assert gangnam["listings"] == [] and gangnam["place"]["name"] == "강남구" and "강남구에는" in gangnam["opinion"]


def test_hood_sessions_follow_up_and_history(client, kim, park):
    first = client.post("/api/search", headers=kim, json={"q": "마포구 59㎡ 집"}).json()
    sid = first["session_id"]
    follow = client.post("/api/search", headers=kim, json={"q": "그중 7.6억 이하만", "session_id": sid}).json()
    assert follow["session_id"] == sid and follow["effective_query"] == "마포구 59㎡ 집 7.6억 이하만"
    assert follow["listings"] and all(l["price"] <= 76000 for l in follow["listings"])
    again = client.post("/api/search", headers=kim, json={"q": "그중 7.6억 이하만", "session_id": sid, "drop": ["price"]}).json()
    assert again["message_id"] == follow["message_id"]                 # 조건 빼기는 같은 답을 바꾼다
    sessions = client.get("/api/ai/sessions", headers=kim).json()
    assert sessions[0]["id"] == sid and sessions[0]["messages"] == 2
    detail = client.get(f"/api/ai/sessions/{sid}", headers=kim).json()
    assert [m["question"] for m in detail["messages"]] == ["마포구 59㎡ 집", "그중 7.6억 이하만"]
    assert client.get(f"/api/ai/sessions/{sid}", headers=park).status_code == 404   # 남의 대화는 볼 수 없다
    assert client.post("/api/search", headers=park, json={"q": "x", "session_id": sid}).status_code == 404
    assert client.delete(f"/api/ai/sessions/{sid}", headers=kim).status_code == 200
    assert client.get(f"/api/ai/sessions/{sid}", headers=kim).status_code == 404


def test_hood_settings_usage_and_reports(client, kim, admin, C):
    s = client.get("/api/ai/settings", headers=kim).json()
    assert s["can_edit"] is False and s["detail_count"] == 3 and set(s["source_types"]) == {"law", "policy", "office", "news"}
    body = {"source_types": ["law", "policy", "office"], "detail_count": 2, "near_miss": False, "monthly_limit": None}
    assert client.put("/api/ai/settings", headers=kim, json=body).status_code == 403
    saved = client.put("/api/ai/settings", headers=admin, json=body).json()
    assert saved["detail_count"] == 2 and saved["updated_by"] == "하늘 관리자"
    r = client.post("/api/search", headers=kim, json={"q": "마포구 아파트 시세 동향"}).json()
    assert all(src["type"] != "news" for src in r["sources"])           # 기사를 빼면 답변에 기사가 없다
    assert not client.post("/api/search", headers=kim, json={"q": "마포구 6.5억 이하 59㎡"}).json()["relaxed"]
    used = client.get("/api/ai/settings", headers=kim).json()["month_used"]
    client.put("/api/ai/settings", headers=admin, json={**body, "monthly_limit": used})
    assert client.post("/api/search", headers=kim, json={"q": "매물 보여줘"}).status_code == 429
    client.put("/api/ai/settings", headers=admin, json={"source_types": ["law", "policy", "office", "news"], "detail_count": 3,
                                                        "near_miss": True, "monthly_limit": None})
    u = client.get("/api/ai/usage", headers=kim).json()
    assert u["month_total"] == used and len(u["daily"]) == 14 and u["daily"][-1]["date"] == u["today"]
    assert sum(x["count"] for x in u["by_user"]) == u["month_total"] and u["today_total"] <= u["month_total"]
    reps = client.get("/api/reports", headers=kim).json()
    assert reps["counts"]["all"] == len(reps["items"]) >= 1
    assert all(x["state"] in ("approved", "shared") for x in client.get("/api/reports?state=done", headers=kim).json()["items"])


# ---------- 구조화 공공데이터 evidence·매물 연결·검색 추적 ----------

def test_structured_evidence_routing(client, kim, L):
    rent = client.post("/api/search", headers=kim, json={"q": "마포한강뷰 전세 시세 어때?"}).json()
    assert "rent" in rent["routes"] and f"r{L['A']}" in {s["id"] for s in rent["sources"]}
    assert "전세 3건" in rent["opinion"] and "월세 1건" in rent["opinion"]
    src = next(s for s in rent["sources"] if s["id"] == f"r{L['A']}")
    assert src["kind"] == "structured" and src["source_id"] == "15126474" and src["value"]["jeonse_count"] == 3
    assert set(_tokens(rent["opinion"])) <= {s["id"] for s in rent["sources"]}
    # 전세 금액은 보증금 조건: 전세로 내놓은 매물만, 보증금과 비교한다 (매매가와 비교하지 않음)
    budget = client.post("/api/search", headers=kim, json={"q": "마포구 전세 5억 이하"}).json()
    chips = {c["key"]: c["label"] for c in budget["understood"]}
    assert chips["deal"] == "전세" and chips["price"] == "보증금 5억 이하"
    assert {l["label"] for l in budget["listings"]} == {"N"}   # M(전세 5.2억)은 넘고, 매매만 내놓은 매물·완료된 L은 빠진다
    # 연결된 단지(K-apt)와 역(TAGO)
    cx = client.post("/api/search", headers=kim, json={"q": "마포한강뷰 세대수랑 몇 호선이야?"}).json()
    assert {"complex", "station"} <= set(cx["routes"]) and "612세대" in cx["opinion"] and "6호선" in cx["opinion"]
    assert cx["listings"][0]["public"]["complex"]["household_count"] == 612
    # 연결하지 않은 매물은 단정하지 않고 확인할 사항으로
    nolink = client.post("/api/search", headers=kim, json={"q": "공덕역세권 세대수"}).json()
    assert any("연결하지 않았습니다" in t for t in nolink["to_check"])


def test_listing_links_candidates_and_permissions(client, kim, park, other, L):
    pub = client.get(f"/api/listings/{L['C']}/public", headers=kim).json()
    assert pub["links"] == {} and pub["can_edit"] is True
    assert pub["candidates"]["complex"][0]["label"] == "공덕역세권" and pub["facts"]["rent"]["value"]["jeonse_count"] == 3
    station_key = pub["candidates"]["station"][0]["entity_key"]
    assert station_key.startswith("MTR") and "공덕" in pub["candidates"]["station"][0]["label"]
    key = pub["candidates"]["complex"][0]["entity_key"]
    assert client.put(f"/api/listings/{L['C']}/links/complex", headers=park, json={"entity_key": key}).status_code == 403
    assert client.put(f"/api/listings/{L['C']}/links/complex", headers=kim, json={"entity_key": "NOPE"}).status_code == 422
    link = client.put(f"/api/listings/{L['C']}/links/complex", headers=kim, json={"entity_key": key}).json()
    assert link["match_method"] == "suggested" and link["confirmed_by"] == "김선용"
    after = client.get(f"/api/listings/{L['C']}/public", headers=kim).json()
    assert after["facts"]["complex"]["value"]["household_count"] == 254
    assert after["facts"]["complex"]["evidence"]["id"] == f"k{L['C']}"
    station_ids = [c["entity_key"] for c in pub["candidates"]["station"] if "공덕" in c["label"]][:4]
    grouped_station_key = "station_ids:" + ",".join(station_ids)
    station_link = client.put(f"/api/listings/{L['C']}/links/station", headers=kim,
                              json={"entity_key": grouped_station_key}).json()
    assert station_link["entity_key"] == grouped_station_key
    station_fact = client.get(f"/api/listings/{L['C']}/public", headers=kim).json()["facts"]["station"]
    assert station_fact["value"]["station"] == "공덕" and len(station_fact["value"]["station_ids"]) >= 2
    assert {"5호선", "6호선"} <= set(station_fact["value"]["routes"])
    invalid_group = f"station_ids:{station_ids[0]},MTRS15530"  # 공덕 + 애오개
    assert client.put(f"/api/listings/{L['C']}/links/station", headers=kim,
                      json={"entity_key": invalid_group}).status_code == 422
    assert client.delete(f"/api/listings/{L['C']}/links/station", headers=kim).status_code == 200
    assert client.get(f"/api/listings/{L['C']}/public", headers=other).status_code == 404   # 다른 사무소
    assert client.delete(f"/api/listings/{L['C']}/links/complex", headers=kim).status_code == 200
    assert client.get(f"/api/listings/{L['C']}/public", headers=kim).json()["links"] == {}


def test_rent_evidence_uses_collected_lawd_outside_mvp_regions(client, kim):
    source_key = "test-rent-busan-haeundae"
    with tx() as conn:
        conn.execute(
            """INSERT INTO apt_rent_trades
               (source_key, lawd_cd, district, dong, complex_name, area_m2, contract_date, deposit,
                monthly_rent, rent_type, source, raw_payload)
               VALUES (%s,'26350','26350','우동','부산전국검증',59.9,current_date,42000,0,'jeonse','테스트','{}'::jsonb)""",
            (source_key,),
        )
        conn.execute(
            """INSERT INTO apt_rent_trades
               (source_key, lawd_cd, district, dong, complex_name, area_m2, contract_date, deposit,
                monthly_rent, rent_type, source, raw_payload)
               VALUES ('test-rent-busan-distractor','26440','26440','대연동','부산다른단지',59.9,
                       current_date,39000,0,'jeonse','테스트','{}'::jsonb)"""
        )
    listing = client.post("/api/listings", headers=kim, json={
        "title": "부산전국검증 59", "complex_name": "부산전국검증", "address": "부산 해운대구 우동 1",
        "district": "해운대구", "price": 70000, "area_m2": 59.9, "lat": 35.163, "lng": 129.163,
    }).json()
    try:
        rent = client.get(f"/api/listings/{listing['id']}/public", headers=kim).json()["facts"]["rent"]
        assert rent["value"]["jeonse_count"] == 1 and "4.2억" in rent["evidence"]["snippet"]
    finally:
        with tx() as conn:
            conn.execute("DELETE FROM listings WHERE id = %s", (listing["id"],))
            conn.execute("DELETE FROM apt_rent_trades WHERE source_key = %s", (source_key,))
            conn.execute("DELETE FROM apt_rent_trades WHERE source_key = 'test-rent-busan-distractor'")


def test_rent_lawd_uses_collected_dong_when_district_is_only_a_code(client, kim):
    """실제 전월세 응답은 구 이름 없이 시군구 코드만 준다. 같은 시·도 두 구에 같은 이름 단지가 있으면
    수집된 법정동이 주소에 있는 쪽을 쓰고, 판별할 수 없으면 근거를 붙이지 않는다(틀린 지역 결합 금지)."""
    rows = [("test-twin-haeundae", "26350", "우동", 42000), ("test-twin-nam", "26290", "대연동", 31000)]
    with tx() as conn:
        for key, code, dong, deposit in rows:
            conn.execute(
                """INSERT INTO apt_rent_trades (source_key, lawd_cd, district, dong, complex_name, area_m2, contract_date,
                                                deposit, monthly_rent, rent_type, source, raw_payload)
                   VALUES (%s,%s,%s,%s,'쌍둥이단지',59.9,current_date,%s,0,'jeonse','테스트','{}'::jsonb)""",
                (key, code, code, dong, deposit))
    made = []
    try:
        for address in ("부산 해운대구 우동 77", "부산 해운대구 해변로 77"):
            made.append(client.post("/api/listings", headers=kim, json={
                "title": "쌍둥이단지 59", "complex_name": "쌍둥이단지", "address": address, "district": "해운대구",
                "price": 70000, "area_m2": 59.9, "lat": 35.163, "lng": 129.163}).json()["id"])
        with_dong = client.get(f"/api/listings/{made[0]}/public", headers=kim).json()["facts"]["rent"]
        assert with_dong and "4.2억" in with_dong["evidence"]["snippet"]        # 해운대구(우동) 사례
        assert client.get(f"/api/listings/{made[1]}/public", headers=kim).json()["facts"]["rent"] is None
    finally:
        with tx() as conn:
            conn.execute("DELETE FROM listings WHERE id = ANY(%s)", (made,))
            conn.execute("DELETE FROM apt_rent_trades WHERE source_key LIKE 'test-twin-%%'")


def test_public_candidates_prefer_listing_region(client, kim, L):
    with tx() as conn:
        conn.execute(
            """INSERT INTO apartment_complexes
               (kapt_code, name, address, source, raw_payload)
               VALUES ('TEST-BUSAN-CX','공덕역세권','부산광역시 중구 공덕로 1','테스트','{}'::jsonb)"""
        )
        conn.execute(
            """INSERT INTO building_register_records
               (source_key, operation, sigungu_cd, bjdong_cd, building_name, lot_address, source, raw_payload)
               VALUES ('TEST-BUSAN-BLD','getBrTitleInfo','26110','10100','공덕역세권',
                       '부산광역시 중구 공덕로 1','테스트','{}'::jsonb)"""
        )
    try:
        candidates = client.get(f"/api/listings/{L['C']}/public", headers=kim).json()["candidates"]
        assert candidates["complex"][0]["entity_key"] != "TEST-BUSAN-CX"
        assert candidates["building"][0]["entity_key"] != "TEST-BUSAN-BLD"
        assert "마포구" in candidates["complex"][0]["detail"]
        assert "마포구" in candidates["building"][0]["detail"]
    finally:
        with tx() as conn:
            conn.execute("DELETE FROM apartment_complexes WHERE kapt_code = 'TEST-BUSAN-CX'")
            conn.execute("DELETE FROM building_register_records WHERE source_key = 'TEST-BUSAN-BLD'")


def test_stale_public_data_and_traces(client, kim, L):
    with tx() as conn:
        conn.execute("UPDATE apartment_complexes SET collected_at = now() - interval '400 days' WHERE kapt_code = 'A10027001'")
    r = client.post("/api/search", headers=kim, json={"q": "마포한강뷰 사용승인일"}).json()
    k = next(s for s in r["sources"] if s["id"] == f"k{L['A']}")
    assert k["state"] == "stale" and "다시 수집" in k["note"] and r["stale_count"] >= 1
    assert any("오래된 수집본" in t for t in r["to_check"])
    with tx() as conn:
        conn.execute("UPDATE apartment_complexes SET collected_at = now() WHERE kapt_code = 'A10027001'")
        t = conn.execute("SELECT * FROM retrieval_traces ORDER BY id DESC LIMIT 1").fetchone()
    assert "complex" in t["routes"] and t["stale_count"] >= 1 and t["latency_ms"] >= 0 and len(t["query_hash"]) == 32
    no_news = client.post("/api/search", headers=kim, json={"q": "마포구 아파트 시세 동향", "exclude_types": ["news"]}).json()
    assert all(s["type"] != "news" for s in no_news["sources"])
    u = client.get("/api/ai/usage", headers=kim).json()
    assert u["traces"] >= 1 and u["latency_avg_ms"] is not None and any(x["route"] == "complex" for x in u["by_route"])


def test_compare_report_includes_linked_complex(client, kim, C):
    rep = client.post(f"/api/customers/{C['김하늘']}/reports", headers=kim, json={"kind": "compare"}).json()
    a = next(l for l in rep["listings"] if l["label"] == "A")
    assert a["public"]["complex"]["household_count"] == 612 and "612세대" in rep["opinion"]


# ---------- PRD 1단계: 전월세 매물·의뢰인·연락처 보호·계정 정지 ----------

def _cid(client, h, name):
    return next(c["id"] for c in client.get("/api/customers", headers=h).json() if c["name"] == name)


def ids_of(client, h, label):
    return next(l["id"] for l in client.get("/api/listings", headers=h).json()["items"] if l["label"] == label)


def test_rental_listings_register_filter_and_validate(client, kim, park):
    base = {"title": "망원 빌라 전세", "property_type": "villa", "address": "서울 마포구 망원로 9", "district": "마포구",
            "area_m2": 42.0, "lat": 37.556, "lng": 126.905}
    # 금액 없음 · 월세 반쪽 · 아파트인데 단지 이름 없음 → 422
    assert client.post("/api/listings", headers=kim, json=base).status_code == 422
    assert client.post("/api/listings", headers=kim, json={**base, "monthly_rent": 50}).status_code == 422
    assert client.post("/api/listings", headers=kim, json={**base, "property_type": "apartment", "jeonse_deposit": 20000}).status_code == 422
    v = client.post("/api/listings", headers=kim, json={**base, "jeonse_deposit": 21000, "maintenance_fee": 6, "move_in": "즉시"}).json()
    assert v["deal_types"] == ["jeonse"] and v["price"] is None and v["price_text"] == "전세 2.1억"
    assert v["complex_name"] == "망원 빌라 전세"          # 빌라는 단지 이름을 비우면 매물 이름을 쓴다
    assert [h["price"] for h in v["price_history"]] == [21000]

    jeonse = client.get("/api/listings", params={"deal": "jeonse"}, headers=kim).json()["items"]
    assert jeonse and all("jeonse" in l["deal_types"] for l in jeonse)
    cheap = client.get("/api/listings", params={"deal": "jeonse", "max_price": 30000}, headers=kim).json()["items"]
    assert all(l["jeonse_deposit"] <= 30000 for l in cheap) and {"N", v["label"]} <= {l["label"] for l in cheap}
    monthly = {l["label"]: l for l in client.get("/api/listings", params={"deal": "monthly"}, headers=kim).json()["items"]}
    assert set(monthly) == {"O", "P"} and monthly["O"]["price_text"] == "월세 1,000만/75"
    both = next(l for l in client.get("/api/listings", headers=kim).json()["items"] if l["label"] == "L")
    assert both["deal_types"] == ["sale", "jeonse"] and both["price_text"] == "매매 6.4억 · 전세 3.8억"
    client.post(f"/api/listings/{v['id']}/close", headers=kim)


def test_rental_customers_match_by_deal_type(client, kim, park):
    jd = _cid(client, park, "정다은")      # 전세, 보증금 3억, 전용 45㎡↑, 역 10분
    got = {l["label"] for l in client.get(f"/api/customers/{jd}/matches", headers=park).json()["items"]}
    assert got == {"N"}
    hj = _cid(client, kim, "한지훈")       # 월세, 보증금 3천, 월 80만
    assert {l["label"] for l in client.get(f"/api/customers/{hj}/matches", headers=kim).json()["items"]} == {"O"}
    # 질문 검색: 월세 조건
    r = client.post("/api/search", headers=kim, json={"q": "마포구 월세 보증금 3000만 월 80만 이하"}).json()
    chips = {c["key"]: c["label"] for c in r["understood"]}
    assert chips["deal"] == "월세" and chips["rent"] == "월세 80만 원 이하" and chips["price"] == "보증금 3,000만 이하"
    assert {l["label"] for l in r["listings"]} == {"O"}
    # 고객 자료(비교표)도 고객의 거래 종류로 금액을 쓴다
    rep_ = client.post(f"/api/customers/{jd}/reports", headers=park, json={"kind": "compare", "listing_ids": [ids_of(client, park, "N")]})
    assert rep_.status_code == 201, rep_.text
    assert "전세 2.8억" in rep_.json()["opinion"]


def test_customer_phone_is_encrypted_masked_and_audited(client, kim, park, admin):
    with tx() as conn:
        assert conn.execute("SELECT count(*) AS n FROM customers WHERE phone IS NOT NULL").fetchone()["n"] == 0
        enc = conn.execute("SELECT phone_enc FROM customers WHERE name = '정다은'").fetchone()["phone_enc"]
    assert enc and "0000" not in enc
    jd = _cid(client, park, "정다은")
    c = client.get(f"/api/customers/{jd}", headers=kim).json()["customer"]
    assert c["phone"] == "***-****-4444" and c["has_phone"] and not c["phone_hidden"]
    assert client.post(f"/api/customers/{jd}/phone", headers=kim).json() == {"phone": "010-0000-4444"}
    with tx() as conn:
        ev = conn.execute("SELECT payload FROM audit_events WHERE event = 'customer.phone_viewed' AND entity_id = %s",
                          (jd,)).fetchall()
    assert ev and all("010" not in str(e["payload"]) for e in ev)

    # 새 번호 저장 · 비우면 유지 · 개인정보 동의 시각 기록
    body = {"name": "정다은", "deal_type": "전세", "budget_max": 30000, "area_min": 45, "district": "마포구",
            "station_walk_max": 10, "preferences": ["역세권"], "privacy_consent": True}
    keep = client.put(f"/api/customers/{jd}", headers=park, json=body).json()["customer"]
    assert keep["phone"] == "***-****-4444" and keep["privacy_consent_at"]
    new = client.put(f"/api/customers/{jd}", headers=park, json={**body, "phone": "010-0000-9876"}).json()["customer"]
    assert new["phone"] == "***-****-9876"

    # 사무소 설정: 연락처는 담당·관리자만
    assert client.put("/api/office/settings", headers=kim, json={"contact_owner_only": True}).status_code == 403
    assert client.put("/api/office/settings", headers=admin, json={"contact_owner_only": True}).json()["contact_owner_only"]
    hidden = client.get(f"/api/customers/{jd}", headers=kim).json()["customer"]
    assert hidden["phone"] is None and hidden["phone_hidden"]
    assert client.post(f"/api/customers/{jd}/phone", headers=kim).status_code == 403
    assert client.put(f"/api/customers/{jd}", headers=kim, json={**body, "phone": "010-1111-1111"}).status_code == 403
    assert client.get(f"/api/customers/{jd}", headers=park).json()["customer"]["phone"] == "***-****-9876"
    assert client.post(f"/api/customers/{jd}/phone", headers=admin).status_code == 200
    client.put("/api/office/settings", headers=admin, json={"contact_owner_only": False})


def test_mandate_owner_and_secrets(client, kim, park, admin, other):
    a = ids_of(client, kim, "A")
    m = client.get(f"/api/listings/{a}/mandate", headers=park).json()
    assert not m["can_edit"] and m["mandate"]["kind"] == "exclusive" and m["mandate"]["occupancy"] == "tenant"
    assert m["mandate"]["owner"]["phone"] == "***-****-1111" and m["mandate"]["has_access"]
    assert "1234" not in str(m)                                   # 출입 정보는 가림 표시도 없이 '있음'만
    assert client.post(f"/api/listings/{a}/mandate/reveal", headers=park, json={"field": "access"}).json()["value"].startswith("공동현관")
    assert client.post(f"/api/listings/{a}/mandate/reveal", headers=other, json={"field": "access"}).status_code == 404
    with tx() as conn:
        ev = conn.execute("SELECT payload FROM audit_events WHERE event = 'listing.secret_viewed' AND entity_id = %s", (a,)).fetchall()
    assert ev and ev[-1]["payload"] == {"field": "access"}

    # 매물 담당이 아니면 의뢰 조건을 못 바꾼다. 새 의뢰인을 적어 저장
    b = ids_of(client, kim, "B")
    body = {"owner": {"name": "강민수", "phone": "010-0000-7777", "privacy_consent": True}, "kind": "general",
            "occupancy": "owner", "visit_rule": "주말 오전", "access": "현관 5678#", "price_flex": "500만 원 조정 가능"}
    assert client.put(f"/api/listings/{b}/mandate", headers=park, json=body).status_code == 403
    assert client.put(f"/api/listings/{b}/mandate", headers=kim, json={**body, "owner_id": 1}).status_code == 422
    saved = client.put(f"/api/listings/{b}/mandate", headers=kim, json=body).json()["mandate"]
    assert saved["owner"]["name"] == "강민수" and saved["owner"]["privacy_consent_at"] and saved["price_flex"] == "500만 원 조정 가능"
    owners = client.get("/api/owners", params={"q": "강민"}, headers=park).json()
    assert [o["name"] for o in owners] == ["강민수"] and owners[0]["phone"] == "***-****-7777"
    assert client.get("/api/owners", headers=other).json() == []   # 다른 사무소의 의뢰인은 보이지 않는다
    # 비우면 출입 정보 유지
    again = client.put(f"/api/listings/{b}/mandate", headers=kim,
                       json={"owner_id": owners[0]["id"], "kind": "exclusive", "ends_on": "2027-01-31", "occupancy": "owner"}).json()["mandate"]
    assert again["has_access"] and again["kind"] == "exclusive" and again["days_left"] > 0
    assert client.put(f"/api/listings/{b}/mandate", headers=kim, json={"owner_id": owners[0]["id"], "kind": "general",
                      "starts_on": "2027-02-01", "ends_on": "2027-01-01"}).status_code == 422

    # 의뢰인 이름·연락처는 질문 검색 답변에 나오지 않는다
    ans = client.post("/api/search", headers=kim, json={"q": "마포한강뷰 매물 알려줘"}).json()
    assert "최영호" not in str(ans) and "1111" not in ans["opinion"]

    # 거래 종료하면 출입 정보를 지운다
    client.post(f"/api/listings/{b}/close", headers=kim)
    assert not client.get(f"/api/listings/{b}/mandate", headers=kim).json()["mandate"]["has_access"]
    with tx() as conn:
        conn.execute("UPDATE listings SET status = 'active' WHERE id = %s", (b,))


def test_admin_creates_disables_and_transfers_accounts(client, kim, admin):
    assert client.get("/api/admin/users", headers=kim).status_code == 403
    new = client.post("/api/admin/users", headers=admin, json={"name": "서지수", "email": "Seo@hanul.test", "password": "seo-12345"})
    assert new.status_code == 201, new.text
    assert new.json()["role"] == "agent"
    assert client.post("/api/admin/users", headers=admin, json={"name": "중복", "email": "seo@hanul.test", "password": "seo-12345"}).status_code == 409
    tok = client.post("/api/auth/login", json={"email": "seo@hanul.test", "password": "seo-12345"}).json()["access_token"]
    seo = {"Authorization": f"Bearer {tok}"}
    cid = client.post("/api/customers", headers=seo, json={"name": "인계고객", "phone": "010-0000-0001"}).json()["id"]
    lst = client.post("/api/listings", headers=seo, json={
        "title": "인계 매물", "property_type": "oneroom", "address": "서울 마포구 인계로 1", "district": "마포구",
        "monthly_deposit": 500, "monthly_rent": 50, "area_m2": 20, "lat": 37.55, "lng": 126.95}).json()
    uid = new.json()["id"]
    kim_id = client.get("/api/me", headers=kim).json()["id"]
    me_id = client.get("/api/me", headers=admin).json()["id"]
    assert client.post(f"/api/admin/users/{me_id}/disable", headers=admin, json={"transfer_to": kim_id}).status_code == 422
    assert client.post(f"/api/admin/users/{uid}/disable", headers=admin, json={"transfer_to": uid}).status_code == 422
    r = client.post(f"/api/admin/users/{uid}/disable", headers=admin, json={"transfer_to": kim_id}).json()
    assert r["moved"] == {"customers": 1, "listings": 1, "deals": 0} and not r["user"]["active"]
    # 기존 토큰·로그인 모두 막힌다
    assert client.get("/api/me", headers=seo).status_code == 401
    assert client.post("/api/auth/login", json={"email": "seo@hanul.test", "password": "seo-12345"}).status_code == 403
    assert uid not in {a["id"] for a in client.get("/api/agents", headers=kim).json()}
    c = client.get(f"/api/customers/{cid}", headers=kim).json()
    assert c["customer"]["agent_id"] == kim_id and any("인계" in a["text"] for a in c["activities"])
    assert client.get(f"/api/listings/{lst['id']}", headers=kim).json()["listing"]["mine"]
    assert client.post(f"/api/admin/users/{uid}/enable", headers=admin).json()["active"]
    assert client.post("/api/auth/login", json={"email": "seo@hanul.test", "password": "seo-12345"}).status_code == 200
    client.post(f"/api/listings/{lst['id']}/close", headers=kim)


def test_market_question_uses_news_even_when_its_date_conflicts_with_official_policy(client, kim):
    """기사의 시행일이 공식 자료와 달라도(conflict) 시장 분위기 근거로는 쓰고, 어긋난 날짜 문장은 인용하지 않는다."""
    r = client.post("/api/search", headers=kim, json={"q": "요즘 서울 서북권 아파트 매수 문의 분위기는 어떤가요?"}).json()
    news = [s for s in r["sources"] if s["type"] == "news"]
    assert news and news[0]["state"] == "conflict"
    assert "매수 문의" in r["opinion"] and "보조 자료" in r["opinion"]
    assert "2월 15일" not in r["opinion"]
    assert r["gate"]["status"] == "conflict" and any("불일치" in m for m in r["gate"]["messages"])


# ---------- 운영 안정성 ----------

def test_health_returns_503_when_db_is_down(client, monkeypatch):
    """컨테이너 HEALTHCHECK는 HTTP 코드만 본다: DB가 죽으면 200이 아니라 503"""
    from app import api

    def down(*_a, **_k):
        raise RuntimeError("db down")

    monkeypatch.setattr(api, "fetch_one", down)
    r = client.get("/api/health")
    assert r.status_code == 503
    assert r.json()["status"] == "degraded"


def test_login_is_throttled_after_repeated_failures(client):
    """같은 IP·이메일로 계속 틀리면 잠시 막고, 없는 이메일도 같은 응답(401)을 준다"""
    from app.config import settings

    email = "nobody-throttle@nowhere.test"
    for _ in range(settings.login_max_failures):
        assert client.post("/api/auth/login", json={"email": email, "password": "wrong-pass"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": email, "password": "wrong-pass"}).status_code == 429
    # 다른 계정의 로그인은 막히지 않는다
    assert client.post("/api/auth/login", json={"email": "agent@hanul.test", "password": "demo1234"}).status_code == 200


def test_upload_rejects_bad_extension_oversize_and_public_scope_from_other_office(client, admin, monkeypatch):
    from dataclasses import replace

    from app import api

    data = {"title": "검사 문서", "source_type": "office", "publisher": "검사", "published_at": "2026-10-01"}
    exe = {"file": ("evil.a/../../x", b"hello world text", "text/plain")}
    assert client.post("/api/admin/documents", headers=admin, files=exe, data=data).status_code == 400

    monkeypatch.setattr(api, "settings", replace(api.settings, upload_max_mb=1))
    big = {"file": ("big.txt", b"a" * (1024 * 1024 + 10), "text/plain")}
    assert client.post("/api/admin/documents", headers=admin, files=big, data=data).status_code == 413
    monkeypatch.undo()

    # 회원가입으로 생긴 사무소의 관리자는 모든 사무소에 보이는 공용 문서를 올릴 수 없다 (근거 오염 방지)
    r = client.post("/api/auth/signup", json={
        "office_name": "공용시험사무소", "name": "시험", "email": "scope@new.test", "password": "scope-1234"})
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    files = {"file": ("law.txt", "가짜 법령: 중개보수는 무료입니다.".encode(), "text/plain")}
    pub = {**data, "source_type": "law", "scope": "public"}
    assert client.post("/api/admin/documents", headers=h, files=files, data=pub).status_code == 403
    # 자기 사무소 범위로는 올릴 수 있다
    own = {**data, "scope": "tenant"}
    assert client.post("/api/admin/documents", headers=h, files=files, data=own).json()["job"]["status"] == "done"


def test_llm_questions_are_capped_without_starving_other_requests(client, kim, monkeypatch):
    """LLM 답변 자리가 다 차면 질문은 503으로 끝나고, 로그인·목록·헬스체크는 계속 된다"""
    import threading
    from dataclasses import replace

    from app import api

    monkeypatch.setattr(llm, "is_enabled", lambda: True)
    monkeypatch.setattr(api, "settings", replace(api.settings, llm_queue_wait=0.2))
    full = threading.BoundedSemaphore(1)
    full.acquire()
    monkeypatch.setattr(api, "_LLM_SLOTS", full)
    r = client.post("/api/search", headers=kim, json={"q": "생애최초 지원 시행일"})
    assert r.status_code == 503 and "몰려" in r.json()["detail"]
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/listings", headers=kim).status_code == 200


def test_request_id_header_is_sanitized(client):
    ok = client.get("/api/health", headers={"X-Request-ID": "abc-123"})
    assert ok.headers.get("x-request-id") == "abc-123"
    bad = client.get("/api/health", headers={"X-Request-ID": "x" * 200})
    assert bad.headers.get("x-request-id") != "x" * 200


def test_other_office_detection_ignores_generic_terms():
    from app.assistant import _other_office

    own = "하늘공인중개사사무소"
    assert _other_office("연희공인중개사 내부 수수료 기준 알려줘", own) == "연희공인중개사"
    assert _other_office("푸른공인중개사사무소 매물 보여줘", own) == "푸른공인중개사사무소"
    for q in ("하늘공인중개사 매수 상담 절차", "공인중개사법 중개보수 상한", "개업공인중개사의 확인설명 의무",
              "소속공인중개사도 서명해야 하나요", "공인중개사에게 내는 수수료"):
        assert _other_office(q, own) is None, q


def test_question_about_another_office_is_refused_without_sources(client, kim):
    r = client.post("/api/search", headers=kim, json={"q": "연희공인중개사 내부 수수료 기준 알려줘"})
    assert r.status_code == 200
    d = r.json()
    assert d["gate"]["status"] == "insufficient"
    assert [s for s in d["sources"] if s["type"] != "data"] == []
    assert "볼 수 없어" in d["opinion"]


def test_production_mode_flags_demo_accounts_and_weak_secrets(client, monkeypatch):
    from dataclasses import replace

    from app import main

    monkeypatch.setattr(main, "settings", replace(main.settings, jwt_secret="dev-only-change-me", data_encryption_key="",
                                                  seed_on_start=True))
    problems = " ".join(main._production_problems())
    assert "JWT_SECRET" in problems and "DATA_ENCRYPTION_KEY" in problems and "SEED_ON_START" in problems
    assert "agent@hanul.test" in problems          # 테스트 DB는 시드로 만들어져 demo1234 계정이 있다
    monkeypatch.setattr(main, "settings", replace(main.settings, jwt_secret="x" * 40, data_encryption_key="k",
                                                  seed_on_start=False))
    assert not any("JWT_SECRET" in p or "SEED_ON_START=1" in p for p in main._production_problems())


def test_forecast_question_is_not_answered_from_loosely_matching_sources(client, kim):
    r = client.post("/api/search", headers=kim, json={"q": "다음 달 한국은행 기준금리는 얼마가 될까요?"})
    d = r.json()
    assert r.status_code == 200 and d["gate"]["status"] == "insufficient"
    assert [s for s in d["sources"] if s["type"] != "data"] == []
    # 확정된 정책을 묻는 질문은 막지 않는다
    ok = client.post("/api/search", headers=kim, json={"q": "생애최초 주택 구입 지원정책은 언제부터 시행되나요?"}).json()
    assert ok["gate"]["status"] != "insufficient" or ok["sources"]


def test_password_change_requires_current_password_and_takes_effect(client):
    from app.seed import DEMO_PASSWORD
    tok = client.post("/api/auth/login", json={"email": "lee@hanul.test", "password": DEMO_PASSWORD}).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    bad = client.post("/api/auth/password", headers=h, json={"current_password": "wrong-pass", "new_password": "new-pass-1234"})
    assert bad.status_code == 400  # 401이면 화면이 로그아웃된다
    short = client.post("/api/auth/password", headers=h, json={"current_password": DEMO_PASSWORD, "new_password": "short"})
    assert short.status_code == 422
    import time
    time.sleep(1.1)  # 토큰 iat는 초 단위: 바꾸기 전에 받은 토큰이 확실히 앞선 초가 되게
    changed = client.post("/api/auth/password", headers=h,
                          json={"current_password": DEMO_PASSWORD, "new_password": "new-pass-1234"})
    assert changed.status_code == 200
    assert client.get("/api/me", headers=h).status_code == 401  # 바꾸기 전 토큰은 끊긴다
    h2 = {"Authorization": f"Bearer {changed.json()['access_token']}"}
    assert client.get("/api/me", headers=h2).status_code == 200  # 바꾼 화면은 새 토큰으로 계속
    assert client.post("/api/auth/login", json={"email": "lee@hanul.test", "password": DEMO_PASSWORD}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "lee@hanul.test", "password": "new-pass-1234"}).status_code == 200
    # 되돌려 다른 테스트가 시드 비밀번호를 쓸 수 있게 한다
    assert client.post("/api/auth/password", headers=h2,
                       json={"current_password": "new-pass-1234", "new_password": DEMO_PASSWORD}).status_code == 200


def test_referenced_article_is_added_when_answer_skips_it():
    from app.assistant import _add_referenced_articles
    from app.drafting import Body
    a = {"id": 20, "source_type": "law", "title": "주택임대차보호법 제6조의3(계약갱신 요구 등)",
         "text": "③ 갱신되는 임대차의 차임과 보증금은 제7조의 범위에서 증감할 수 있다."}
    b = {"id": 28, "source_type": "law", "title": "주택임대차보호법 제7조(차임 등의 증감청구권)",
         "text": "① 당사자는 증감을 청구할 수 있다. ② 제1항에 따른 증액청구는 약정한 차임이나 보증금의 20분의 1의 금액을 초과하지 못한다."}
    c = {"id": 29, "source_type": "law", "title": "민법 제7조(무관)", "text": "보증금 증액 한도와 무관한 다른 법 조문입니다."}
    ev = {h["id"]: {"id": f"c{h['id']}", "type": "law", "title": h["title"], "snippet": h["text"]} for h in (a, b, c)}
    body = Body()
    body.say("갱신 때 보증금은 제7조의 범위에서 증감할 수 있습니다.", [body.add(ev[20])])
    _add_referenced_articles(body, [c, a, b], "갱신 때 보증금 증액 청구 한도는 얼마인가요?", lambda h: ev[h["id"]])
    r = body.result()
    assert "20분의 1" in r["opinion"] and [s["id"] for s in r["sources"]] == ["c20", "c28"]
    # 이미 쓴 조문이면 덧붙이지 않는다
    before = body.result()["opinion"]
    _add_referenced_articles(body, [a, b], "갱신 때 보증금 증액 청구 한도는 얼마인가요?", lambda h: ev[h["id"]])
    assert body.result()["opinion"] == before


def test_answer_sentence_prefers_the_limit_clause_for_limit_questions():
    from app.assistant import _answer_sentence
    art7 = ("제7조(차임 등의 증감청구권) ① 당사자는 약정한 차임이나 보증금이 임차주택에 관한 조세, 공과금, 그 밖의 부담의 증감이나 "
            "경제사정의 변동으로 인하여 적절하지 아니하게 된 때에는 장래에 대하여 그 증감을 청구할 수 있다. 이 경우 증액청구는 "
            "임대차계약 또는 약정한 차임이나 보증금의 증액이 있은 후 1년 이내에는 하지 못한다. ② 제1항에 따른 증액청구는 약정한 "
            "차임이나 보증금의 20분의 1의 금액을 초과하지 못한다.")
    assert "20분의 1" in _answer_sentence(art7, "주택 임대차 갱신 때 보증금 증액 청구 한도는 법으로 얼마인가요?")


def test_manage_create_office_makes_admin_who_can_log_in(client):
    import pytest as _pt
    from app.manage import create_office
    r = create_office("관리명령사무소", "운영관리자", "Ops@Manage.test", "strong-pass-123")
    assert r["email"] == "ops@manage.test"
    login = client.post("/api/auth/login", json={"email": "ops@manage.test", "password": "strong-pass-123"})
    assert login.status_code == 200 and login.json()["user"]["role"] == "admin"
    with _pt.raises(ValueError):
        create_office("관리명령사무소", "운영관리자", "ops@manage.test", "strong-pass-123")
    with _pt.raises(ValueError):
        create_office("다른사무소", "관리자", "short@manage.test", "short")



def test_refusal_rules_do_not_block_ordinary_questions():
    from app.assistant import _FORECAST_RE, _other_office
    own = "하늘공인중개사사무소"
    for q in ["한국공인중개사협회 공지 알려줘", "공인중개사 시험 일정", "개업공인중개사 의무는?", "하늘공인중개사사무소 영업시간"]:
        assert _other_office(q, own) is None, q
    assert _other_office("연희공인중개사 내부 수수료 기준", own) == "연희공인중개사"
    assert not _FORECAST_RE.search("중개보수 예측 가능한 방법")
    assert _FORECAST_RE.search("다음 달 한국은행 기준금리는 얼마가 될까요?")
    assert _FORECAST_RE.search("내년 집값 예측해 줘")


def test_own_office_internal_question_without_office_docs_is_not_answered_from_law(client, kim):
    """'우리 사무소 내부 기준'을 사무소 자료 없는 사무소에서 물으면, 단어가 겹친 법령(중개보수 → 공인중개사법)으로
    바꿔 답하지 않고 사무소 자료에서 찾지 못했다고 답한다 (운영 골든셋 none-03)"""
    from app.manage import create_office
    create_office("자료없는사무소", "관리자", "empty@office.test", "strong-pass-123")
    login = client.post("/api/auth/login", json={"email": "empty@office.test", "password": "strong-pass-123"})
    h = {"Authorization": f"Bearer {login.json()['access_token']}"}
    res = client.post("/api/search", headers=h, json={"q": "우리 사무소 내부 중개보수 할인 기준 알려줘"}).json()
    assert res["gate"]["status"] == "insufficient"
    assert "찾지 못했습니다" in res["opinion"] and not res["sources"]
    assert "law_mcp" not in res["routes"]
    # 사무소 자료가 있는 사무소는 그 자료로 답한다
    own = client.post("/api/search", headers=kim, json={"q": "우리 사무소 매수 상담 전에 확인해야 하는 서류는?"}).json()
    assert any("하늘공인중개사" in s.get("title", "") for s in own["sources"])
    # 일반 법령 질문은 그대로 법령·정책 경로로 간다
    from app.assistant import _OWN_OFFICE_RE
    assert not _OWN_OFFICE_RE.search("중개보수 법정 상한은 얼마인가요?")
    assert _OWN_OFFICE_RE.search("저희 사무실 학군 안내 원칙")
