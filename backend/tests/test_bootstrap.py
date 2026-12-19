"""운영 초기 적재(app.bootstrap): 본문 추출, 공공누리 검사, 중복 없는 적재, 공공데이터 수집 위임."""
import json
from datetime import date

import httpx
import pytest

from app import bootstrap, db
from app.bootstrap import FetchedDoc

PAGE = """<html><head><title>정책 소식 - 정책뉴스 | 대한민국 정책브리핑</title><script>var x=1;</script></head>
<body><nav>메뉴 홈 뉴스</nav>
<div class="article_head"><span class="info">2026.08.20</span></div>
<div class="article_body"><div class="view_cont">
<p>국토교통부는 전월세 안심신탁을 출시한다고 밝혔다.</p><p>대상은 시세 20억 원 이하 주택이다.<br>세부 내용은 공고를 따른다.</p>
</div></div>
<div class="article_footer">이 저작물은 공공누리 제1유형(출처표시)의 조건에 따라 이용할 수 있습니다.</div>
<footer>저작권 안내</footer></body></html>"""


@pytest.fixture(scope="module")
def database():
    if db.pool.closed:
        db.open_pool()
    db.init_schema()
    yield


def test_extract_html_takes_article_body_only_and_reads_license_outside_it():
    body, whole = bootstrap.extract_html(PAGE)
    assert body.splitlines() == ["국토교통부는 전월세 안심신탁을 출시한다고 밝혔다.", "대상은 시세 20억 원 이하 주택이다.",
                                 "세부 내용은 공고를 따른다."]
    assert "메뉴" not in body and "var x" not in whole and "저작권 안내" not in whole
    assert bootstrap.license_of(whole) == "KOGL-1"
    assert bootstrap.license_of("공공누리 제4유형(출처표시+상업적 이용금지+변경금지)") == "KOGL-4"
    assert bootstrap.license_of("출처 표시 없음") is None
    assert bootstrap.html_title(PAGE).startswith("정책 소식")


def test_fetch_document_rejects_plain_http_and_parses_html():
    with pytest.raises(ValueError):
        bootstrap.fetch_document("http://example.test/a")
    resp = httpx.Response(200, text=PAGE, headers={"content-type": "text/html; charset=utf-8"},
                          request=httpx.Request("GET", "https://example.test/a"))
    got = bootstrap.fetch_document("https://example.test/a", get=lambda _u: resp)
    assert got.ext == "html" and got.license == "KOGL-1" and "안심신탁" in got.text


def test_recent_months_skips_current_month_and_wraps_year():
    assert bootstrap.recent_months(3, date(2026, 2, 10)) == ["202601", "202512", "202511"]


def test_load_plan_validates_entries(tmp_path):
    p = tmp_path / "plan.json"
    p.write_text(json.dumps({"documents": [{"url": "https://x.test", "title": "t", "source_type": "office",
                                            "publisher": "p", "published_at": "2026-01-01"}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="source_type"):
        bootstrap.load_plan(p)
    p.write_text(json.dumps({"public_data": {"trades": {"lawd_cd": ["1144"]}}}), encoding="utf-8")
    with pytest.raises(ValueError, match="lawd_cd"):
        bootstrap.load_plan(p)


def test_shipped_plan_is_valid():
    plan = bootstrap.load_plan(db.SCHEMA_PATH.parents[1] / "data" / "bootstrap" / "public.json")
    assert plan.documents and plan.allowed_licenses == {"KOGL-1"}
    assert all(d.url.startswith("https://") for d in plan.documents)
    assert len({d.url for d in plan.documents}) == len(plan.documents)


def _plan(*docs):
    return bootstrap.Plan(documents=list(docs), trades={}, rents={}, complexes=[], buildings=[], subway_stations=[],
                          allowed_licenses=frozenset({"KOGL-1"}))


def _entry(url, title):
    return bootstrap.DocEntry(url=url, title=title, source_type="policy", publisher="국토교통부",
                              published_at=date(2026, 8, 20), region="전국")


def test_run_documents_ingests_public_docs_once_and_skips_restricted_licenses(database):
    text = "전월세 안심신탁 부트스트랩 시험 문서. " * 20
    pages = {
        "https://example.test/ok": FetchedDoc(text=text, raw=text.encode(), ext="html", license="KOGL-1"),
        "https://example.test/nd": FetchedDoc(text=text + "다름", raw=b"x", ext="html", license="KOGL-4"),
        "https://example.test/short": FetchedDoc(text="짧음", raw=b"x", ext="html", license="KOGL-1"),
    }
    plan = _plan(_entry("https://example.test/ok", "부트스트랩 시험 문서"),
                 _entry("https://example.test/nd", "변경금지 문서"),
                 _entry("https://example.test/short", "본문 없는 문서"))
    lines: list[str] = []
    first = bootstrap.run_documents(plan, lines.append, fetch=pages.__getitem__)
    assert first == {"created": 1, "existing": 0, "skipped": 1, "failed": 1}
    again = bootstrap.run_documents(plan, lines.append, fetch=pages.__getitem__)
    assert again["created"] == 0 and again["existing"] == 1
    with db.tx() as conn:
        doc = conn.execute("SELECT tenant_id, license, url FROM documents WHERE title = '부트스트랩 시험 문서'").fetchall()
        assert len(doc) == 1 and doc[0]["tenant_id"] is None and doc[0]["license"] == "KOGL-1"
        assert not conn.execute("SELECT 1 FROM documents WHERE title = '변경금지 문서'").fetchone()
        jobs = conn.execute("SELECT status FROM ingest_jobs WHERE kind = 'bootstrap:document'").fetchall()
        assert {j["status"] for j in jobs} == {"done", "skipped", "failed"}


def test_run_public_data_uses_collectors_and_counts_failures(database):
    from app import public_catalog, public_sources

    calls = []

    def trades(code, ym):
        calls.append(("trades", code, ym))
        return []

    def fetcher(dataset_id, params):
        calls.append((dataset_id, params))
        if dataset_id == public_sources.SUBWAY_DATASET:
            raise public_catalog.PublicDataUnavailable("portal down")
        return []

    plan = bootstrap.Plan(documents=[], trades={"lawd_cd": ["11440"], "months": 2},
                          rents={"lawd_cd": ["11440"], "months": 1}, complexes=["A1"],
                          buildings=[{"sigungu_cd": "11440", "bjdong_cd": "10100"}], subway_stations=["공덕"],
                          allowed_licenses=frozenset({"KOGL-1"}))
    r = bootstrap.run_public_data(plan, lambda _l: None, today=date(2026, 12, 19), fetch_trades=trades, fetcher=fetcher)
    assert r == {"ok": 5, "failed": 1}
    assert ("trades", "11440", "202611") in calls and ("trades", "11440", "202610") in calls
    assert (public_sources.RENT_DATASET, {"LAWD_CD": "11440", "DEAL_YMD": "202611"}) in calls
    assert (public_sources.BUILDING_DATASET, {"sigunguCd": "11440", "bjdongCd": "10100"}) in calls


def test_seed_demo_fills_existing_office_without_touching_public_data(database):
    """운영의 기존 사무소에 시연 샘플을 넣는다. 공용 문서·공공데이터는 그대로이고, 다시 실행해도 중복되지 않는다"""
    from app import db
    from app.manage import create_office
    from app import places, seed_seoul
    from app.seed import LISTINGS_T1, RENTALS_T1, seed_demo

    create_office("시연준비사무소", "관리자", "demo-admin@office.test", "strong-pass-123")
    with db.pool.connection() as conn:
        public_before = conn.execute("SELECT count(*) AS n FROM documents WHERE tenant_id IS NULL").fetchone()["n"]
        trades_before = conn.execute("SELECT count(*) AS n FROM apt_trades").fetchone()["n"]
    r = seed_demo("Demo-Admin@office.test")
    seoul = len(seed_seoul.build(r["tenant_id"]))
    assert seoul >= 100 and r["seoul_listings"] == seoul
    assert r["created"] and r["listings"] == len(LISTINGS_T1) + len(RENTALS_T1) + seoul
    assert r["customers"] >= 7 and r["deals"] >= 13 and r["documents"] >= 1
    with db.pool.connection() as conn:
        assert conn.execute("SELECT count(*) AS n FROM documents WHERE tenant_id IS NULL").fetchone()["n"] == public_before
        assert conn.execute("SELECT count(*) AS n FROM apt_trades").fetchone()["n"] == trades_before
        owners = conn.execute("SELECT DISTINCT agent_id FROM listings WHERE tenant_id = %s", (r["tenant_id"],)).fetchall()
        assert len(owners) == 1  # 샘플 담당자는 그 관리자 한 명
        rows = conn.execute("SELECT district, lat, lng, price, jeonse_deposit, monthly_rent, property_type FROM listings "
                            "WHERE tenant_id = %s AND label LIKE 'S%%'", (r["tenant_id"],)).fetchall()
        assert {x["district"] for x in rows} == set(places.GU_CENTER)  # 서울 25개 구 모두
        assert all(places.distance_m(x["lat"], x["lng"], *places.GU_CENTER[x["district"]]) < 8000 for x in rows)
        assert any(x["jeonse_deposit"] for x in rows) and any(x["monthly_rent"] for x in rows)
        assert {"apartment", "officetel", "villa"} <= {x["property_type"] for x in rows}
        # 서울 매물에 묶인 샘플 거래: 마포구 밖에서도 모든 단계가 거래 화면에 보인다
        deals = conn.execute("""SELECT d.stage, l.district, l.label, c.district AS want, c.budget_max,
                                       coalesce(l.price, l.jeonse_deposit, l.monthly_deposit) AS money
                                FROM deals d JOIN listings l ON l.id = d.listing_id JOIN customers c ON c.id = d.customer_id
                                WHERE d.tenant_id = %s AND l.label LIKE 'S%%'""", (r["tenant_id"],)).fetchall()
        assert len(deals) == r["seoul_deals"] >= 10
        assert {x["stage"] for x in deals} == {"intro", "visit", "nego", "contract", "done", "dropped"}
        assert len({x["district"] for x in deals}) >= 6 and all(x["money"] <= x["budget_max"] for x in deals)
    assert seed_demo("demo-admin@office.test")["created"] is False
    with pytest.raises(ValueError):
        seed_demo("nobody@office.test")


def test_seoul_demo_listings_sit_near_their_station():
    """서울 전역 샘플은 기준 역에서 700m 안에 있고 도보 분은 거리와 맞는다. 같은 사무소면 같은 결과다"""
    from app import places, seed_seoul
    rows = seed_seoul.build(7)
    assert rows == seed_seoul.build(7) and len({r["label"] for r in rows}) == len(rows)
    stations = {name: (lat, lng) for st in seed_seoul.STATIONS.values() for name, lat, lng in st}
    for r in rows:
        d = places.distance_m(r["lat"], r["lng"], *stations[r["station"]])
        assert 140 <= d <= 710, (r["label"], d)
        assert r["station_walk_min"] >= 2 and abs(r["station_walk_min"] - d * 1.3 / 80) <= 1.5, (r["label"], d)
        assert sum(x is not None for x in (r["price"], r["jeonse_deposit"], r["monthly_rent"])) == 1
