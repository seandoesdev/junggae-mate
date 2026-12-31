import unittest
from datetime import date
from app.rag_refresh import candidates

TODAY = date(2026, 12, 19)


class IndexTest(unittest.TestCase):
    def test_news(self):
        row = """<li><a href="/news/policyNewsView.do?newsId=148968271&amp;ref=1">
            <strong>전세 보증금 보호</strong><span>2026.11.01 통계</span>
            <time>2026.12.18</time></a></li>"""
        self.assertEqual(list(candidates(row * 2, "news", TODAY)), [
            ("https://www.korea.kr/news/policyNewsView.do?newsId=148968271",
             "전세 보증금 보호", date(2026, 12, 18))])
        for html in (row.replace("전세 보증금 보호", "과학 연구"),
                     row.replace("2026.12.18", "2027.01.02")):
            self.assertEqual(list(candidates(html, "news", TODAY)), [])
        with self.assertRaises(ValueError):
            list(candidates(row.replace("/news/", "https://example.org/news/"), "news", TODAY))

    def test_policy(self):
        html = """<tr><td>국토교통부</td><td><a href="/briefing/policyBriefingView.do?newsId=156794562">
            주택 공급 계획</a></td><td>2026-12-19</td></tr>"""
        self.assertEqual(list(candidates(html, "policy", TODAY))[0][1:], ("주택 공급 계획", TODAY))

    def test_changed_layout(self):
        with self.assertRaises(ValueError):
            list(candidates("<html></html>", "news", TODAY))


def test_collect_to_pgvector_and_citation(monkeypatch):
    import httpx
    from app import db, rag, rag_refresh as refresh

    db.open_pool()
    db.init_schema()
    monkeypatch.setattr(refresh.time, "sleep", lambda _: None)
    index = """<li><a href="/news/policyNewsView.do?newsId=148123456">
        전세 보증금 반환 상담 안내</a>2026.12.18</li>"""
    subject = "전세 보증금 반환 상담 안내"
    body = (subject + " 관련 서류를 확인하고 상담 기관에 문의합니다. ") * 12
    page = f'<title>{subject}</title><div class="view_cont">{body}</div>공공누리 제1유형'

    def get(url, **kwargs):
        return httpx.Response(200, text=index if "List.do" in url else page,
                              request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    assert refresh.collect("news", TODAY) == (1, 0)
    assert refresh.collect("news", TODAY) == (0, 0)
    doc_id = refresh.check_index(TODAY)
    with db.tx() as conn:
        row = conn.execute("SELECT vector_dims(embedding) AS dim FROM chunks WHERE document_id=%s",
                           (doc_id,)).fetchone()
        assert row["dim"] == 384
        hits = rag.search(conn, 1, subject, source_types=["news"], as_of=TODAY)
        ev = rag.to_evidence(next(h for h in hits if h["document_id"] == doc_id))
        assert ev["url"].endswith("148123456") and ev["state"] == "warning"
        assert subject in ev["snippet"]
    page = page.replace("제1유형", "제4유형").replace("서류", "자료")
    assert refresh.collect("news", TODAY) == (0, 0)
