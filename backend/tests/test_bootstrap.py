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
