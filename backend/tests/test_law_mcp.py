"""법령 MCP 클라이언트: 외부 서버 대신 가짜 도구 응답으로 검증한다."""
from dataclasses import replace
from datetime import date

import pytest

from app import law_mcp, rag
from app.config import settings
from app.db import init_schema, open_pool, pool, tx

AS_OF = date(2026, 12, 18)

SITUATION = {"결과": [
    {"법령명": "부동산 거래신고 등에 관한 법률", "조문": "제3조", "조문제목": "부동산 거래의 신고", "law_id": "012480",
     "조문번호": 3, "가지번호": "", "시행일자": "20261217",
     "발췌": "제3조(부동산 거래의 신고) 거래당사자는 매매계약을 체결한 경우 거래계약의 체결일부터 30일 이내에 신고하여야 한다."},
    {"법령명": "부동산 거래신고 등에 관한 법률", "조문": "제3조", "조문제목": "부동산 거래의 신고", "law_id": "012480",
     "조문번호": 3, "가지번호": "", "시행일자": "20261217", "발췌": "중복 행"},
    {"법령명": "수산자원관리법", "조문": "제14조", "조문제목": "어구의 사용 금지", "law_id": "999999",
     "조문번호": 14, "가지번호": "", "시행일자": "20250101", "발췌": "누구든지 폭발물을 사용하여 수산자원을 포획하여서는 아니 된다."},
]}

ARTICLE = {"법령명": "부동산 거래신고 등에 관한 법률", "조문": "제3조", "제목": "부동산 거래의 신고",
           "본문": "제3조(부동산 거래의 신고)", "시행일자": "20261217",
           "출처": "https://www.law.go.kr/법령/부동산거래신고법/제3조",
           "항": [{"항번호": "①", "내용": "① 거래당사자는 거래계약의 체결일부터 30일 이내에 공동으로 신고하여야 한다.",
                   "호": [{"호번호": "1.", "내용": "1. 부동산의 매매계약",
                          "목": [{"목번호": "가.", "내용": "가. 공급계약 지위"}]}]},
                  {"항번호": "②", "내용": "② 일방이 거부하면 단독으로 신고할 수 있다."}]}

UPCOMING = {"결과": "시행예정 있음", "출처": "https://www.law.go.kr/LSW/lsInfoP.do?lsId=012480",
            "대상": {"시행일자": "20270617", "공포일자": "20260616"},
            "대비": {"변경조문": [
                {"구분": "개정", "조문": "제3조(부동산 거래의 신고)", "신": "제3조(부동산 거래의 신고) 시험용 개정 문구: 15일 이내에 신고하여야 한다."},
                {"구분": "신설", "조문": "제3조의2(다른 조문)", "신": "인용하지 않은 조문이라 붙지 않아야 한다."}]}}


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(law_mcp, "settings", replace(settings, law_mcp_enabled=True, law_mcp_url="https://law.test/mcp"))
    monkeypatch.setattr(law_mcp, "_down_until", 0.0)
    law_mcp._cache.clear()
    yield
    law_mcp._cache.clear()


def _fake_tools(monkeypatch, calls: list):
    def fake(name, arguments):
        calls.append((name, arguments))
        return {"search_situation": SITUATION, "get_article": ARTICLE, "get_upcoming_changes": UPCOMING}[name]
    monkeypatch.setattr(law_mcp, "call_tool", fake)


def test_scrub_removes_contacts_before_sending():
    q = law_mcp.scrub("010-1234-5678 고객 메일 kim@example.com 실거래 신고 기한은?")
    assert "1234" not in q and "@" not in q and "실거래 신고 기한" in q


def test_article_text_flattens_paragraphs_items_and_subitems():
    text = law_mcp.article_text(ARTICLE)
    assert text.splitlines()[0] == "제3조(부동산 거래의 신고)"
    assert "30일 이내" in text and "1. 부동산의 매매계약" in text and "가. 공급계약 지위" in text and "② 일방이" in text


def test_situation_drops_duplicates_and_unrelated_articles(enabled, monkeypatch):
    calls = []
    _fake_tools(monkeypatch, calls)
    rows = law_mcp.situation("아파트 매매 계약 후 실거래 신고는 언제까지 해야 하나요?")
    assert [r["law_id"] for r in rows] == ["012480"]
    law_mcp.situation("아파트 매매 계약 후 실거래 신고는 언제까지 해야 하나요?")
    assert [c[0] for c in calls] == ["search_situation"]  # 같은 질문은 캐시


def test_disabled_client_makes_no_calls(monkeypatch):
    monkeypatch.setattr(law_mcp, "settings", replace(settings, law_mcp_enabled=False))
    monkeypatch.setattr(law_mcp, "call_tool", lambda *a: pytest.fail("호출하면 안 됨"))
    assert law_mcp.fetch_hits(None, "실거래 신고 기한", as_of=AS_OF) == []


def test_failure_returns_empty_and_cools_down(enabled, monkeypatch):
    def boom(name, arguments):
        raise law_mcp.LawMCPError("down")
    monkeypatch.setattr(law_mcp, "call_tool", boom)
    assert law_mcp.fetch_hits(None, "실거래 신고 기한", as_of=AS_OF) == []
    monkeypatch.setattr(law_mcp, "call_tool", lambda *a: pytest.fail("쉬는 동안 부르면 안 됨"))
    assert law_mcp.fetch_hits(None, "실거래 신고 기한", as_of=AS_OF) == []


def test_fetch_hits_stores_articles_as_public_law_and_flags_upcoming_change(enabled, monkeypatch):
    calls = []
    _fake_tools(monkeypatch, calls)
    if pool.closed:
        open_pool()
    init_schema()
    with tx() as conn:
        hits = law_mcp.fetch_hits(conn, "아파트 매매 계약 후 실거래 신고는 언제까지 해야 하나요?", as_of=AS_OF)
        assert len(hits) == 2
        current, pending = hits
        assert current["source_type"] == "law" and "30일 이내" in current["text"]
        assert current["effective_date"] == date(2026, 12, 17) and current["url"].startswith("https://www.law.go.kr")
        assert pending["effective_date"] == date(2027, 6, 17) and "15일 이내" in pending["text"]
        assert "인용하지 않은" not in pending["text"]
        assert conn.execute("SELECT tenant_id FROM documents WHERE id = %s",
                            (current["document_id"],)).fetchone()["tenant_id"] is None

        gate = rag.evidence_gate(hits, as_of=AS_OF, policy_question=True)
        assert gate["status"] == "ok"
        assert [f["kind"] for f in gate["findings"]] == ["not_effective"]
        assert gate["evidence"][f"c{pending['id']}"]["state"] == "warning"

        again = law_mcp.fetch_hits(conn, "아파트 매매 계약 후 실거래 신고는 언제까지 해야 하나요?", as_of=AS_OF)
        assert [h["document_id"] for h in again] == [h["document_id"] for h in hits]  # 같은 조문은 한 번만 저장
        conn.execute("DELETE FROM documents WHERE id = ANY(%s)", ([h["document_id"] for h in hits],))


def test_referenced_articles_follow_same_law_only():
    """1위 조문이 같은 법의 다른 조문을 가리키면 따라가고, 다른 법령·시행령·이미 있는 조문은 건너뛴다"""
    from app.law_mcp import _referenced

    row = {"law_id": "001", "조문번호": "6", "가지번호": "3", "법령명": "주택임대차보호법"}
    text = ("① 임대인은 제6조제1항 전단의 기간 이내에 요구하면 거절하지 못한다. 「민법」 제635조에 따른다. "
            "③ 차임과 보증금은 제7조의 범위에서 증감할 수 있다. 영 제2조에 따른다. 제6조의3을 본다.")
    have = {("001", "6", "3")}
    refs = _referenced(row, text, have)
    assert [(r["조문번호"], r["가지번호"]) for r in refs] == [("6", ""), ("7", "")]


def test_unrelated_laws_are_not_used_or_stored(enabled, monkeypatch):
    """의미검색 1위가 다른 분야 법이면 건너뛰고, 그 뒤의 중개 실무 법령을 기준으로 삼는다."""
    livestock = {"법령명": "가축전염병 예방법", "조문": "제30조", "조문제목": "동물검역관의 자격 및 권한",
                 "law_id": "888888", "조문번호": 30, "가지번호": "", "시행일자": "20261001", "발췌": "검역관은 수의사여야 한다."}
    monkeypatch.setattr(law_mcp, "call_tool", lambda name, args: {"결과": [livestock]} if name == "search_situation" else {})
    assert law_mcp.situation("검역 기간 계약 해제") == []
    law_mcp._cache.clear()
    rows = [livestock] + SITUATION["결과"]
    monkeypatch.setattr(law_mcp, "call_tool", lambda name, args: {"결과": rows} if name == "search_situation" else {})
    picked = law_mcp.situation("거래 신고 기한")
    assert [r["law_id"] for r in picked] == ["012480"]
    assert law_mcp.is_domain_law("주택임대차보호법") and law_mcp.is_domain_law("민법")
    assert not law_mcp.is_domain_law("가축전염병 예방법") and not law_mcp.is_domain_law("수산자원관리법")
