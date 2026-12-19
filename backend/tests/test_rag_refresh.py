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
