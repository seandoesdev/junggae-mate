"""공용 RAG 갱신. python -m app.rag_refresh [--once]"""
import argparse
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

KST = timezone(timedelta(hours=9))
HOST = "https://www.korea.kr"
SOURCES = {"news": "/news/policyNews", "policy": "/briefing/policyBriefing"}
TOPICS = re.compile(
    "부동산|임대차|임대인|임차인|보증금|전세|월세|주거|주택|아파트|청약|재개발|재건축|"
    "정비사업|공인중개|중개보수|신도시|토지거래|분양|실거래|주담대|담보대출|취득세|양도세|종부세|상가임대")
QUESTIONS = (
    "주택임대차보호법 대항력과 우선변제권 요건",
    "주택임대차보호법 계약갱신요구권과 차임 증액 제한",
    "상가건물 임대차보호법 권리금 회수 기회 보호",
    "공인중개사법 중개대상물 확인 설명 의무",
    "공인중개사법 중개보수와 실비",
    "부동산 거래신고 등에 관한 법률 주택 임대차 계약 신고",
    "부동산 거래신고 등에 관한 법률 토지거래허가구역",
    "민법 매매계약 해약금과 계약 해제",
)
log = logging.getLogger("rag-refresh")


class Index(HTMLParser):
    """목록의 같은 행에서 링크, 제목, 게시일을 읽는다."""
    def __init__(self, prefix):
        super().__init__()
        self.path = prefix + "View.do"
        self.stack = []
        self.items = {}

    def handle_starttag(self, tag, attrs):
        if tag in ("li", "tr"):
            self.stack.append([tag, [], None])
        if tag == "a" and self.stack:
            url = urlsplit(dict(attrs).get("href") or "")
            if url.netloc and url.hostname not in ("www.korea.kr", "korea.kr"):
                return
            if url.path not in (self.path, self.path.split("/")[-1], "." + self.path):
                return
            key = parse_qs(url.query).get("newsId", [""])[0]
            if re.fullmatch("[0-9]{6,12}", key):
                self.stack[-1][2] = HOST + self.path + "?newsId=" + key

    def handle_data(self, text):
        if self.stack and text.strip():
            self.stack[-1][1].append(" ".join(text.split()))

    def handle_endtag(self, tag):
        if not self.stack or tag != self.stack[-1][0]:
            return
        _, parts, url = self.stack.pop()
        if not url:
            return
        matches = re.findall(r"(?<!\d)(20\d\d)[.-](\d{1,2})[.-](\d{1,2})(?!\d)", " ".join(parts))
        if matches:
            try:
                self.items[url] = (parts, date(*map(int, matches[-1])))
            except ValueError:
                pass


def candidates(html, kind, today):
    parser = Index(SOURCES[kind])
    parser.feed(html)
    parser.close()
    if not parser.items:
        raise ValueError("목록에서 게시일과 링크를 찾지 못했습니다")
    for url, (parts, published) in parser.items.items():
        title = next((p for p in parts if TOPICS.search(p)), None)
        if title and published <= today:
            yield url, title[:180], published


def collect(kind, today):
    import httpx
    from . import bootstrap as b

    response = httpx.get(HOST + SOURCES[kind] + "List.do", timeout=25,
                         headers={"User-Agent": b.USER_AGENT})
    response.raise_for_status()
    count = errors = 0
    for url, title, published in candidates(response.text, kind, today):
        try:
            time.sleep(1)
            doc = b.fetch_document(url, get=lambda u: httpx.get(
                u, timeout=30, headers={"User-Agent": b.USER_AGENT}))
            if doc.license != "KOGL-1" or not TOPICS.search(doc.text):
                continue
            if doc.page_title:
                title = doc.page_title.rsplit(" - ", 1)[0].strip() or title
            entry = b.DocEntry(url, title, kind, "대한민국 정책브리핑", published)
            plan = b.Plan([entry], {}, {}, [], [], [], frozenset({"KOGL-1"}))
            stats = b.run_documents(plan, log.info, fetch=lambda _: doc)
            count += stats["created"]
            errors += stats["failed"]
        except Exception:
            log.exception("문서 수집 실패 %s", url)
            errors += 1
    return count, errors


def laws(today):
    from . import db, law_mcp

    count = errors = 0
    for query in QUESTIONS:
        try:
            with db.tx() as conn:
                hits = law_mcp.fetch_hits(conn, query, as_of=today)
            count += len(hits)
            errors += int(not hits)
        except Exception:
            log.exception("법령 조회 실패 %s", query)
            errors += 1
        time.sleep(2)
    return count, errors


def initial():
    from pathlib import Path
    from . import bootstrap as b

    plan = b.load_plan(Path(__file__).resolve().parents[1] / "data/bootstrap/public.json")
    result = b.run_documents(plan, log.info)
    return result["created"], result["failed"]


def check_index(today):
    """실제 공용 청크를 다시 검색하고 인용 근거까지 변환한다."""
    from . import db, rag
    from .embedding import EMBED_MODEL

    with db.tx() as conn:
        sample = conn.execute("""
            SELECT d.id, d.title, d.source_type, c.text
            FROM documents d JOIN chunks c ON c.document_id=d.id
            WHERE d.tenant_id IS NULL AND c.tenant_id IS NULL AND d.embed_model=%s
              AND d.published_at<=%s AND d.source_type IN ('news','policy','law')
              AND d.url LIKE 'https://%%' AND d.title NOT LIKE '[샘플]%%'
            ORDER BY d.id DESC, c.ord LIMIT 1
        """, (EMBED_MODEL, today)).fetchone()
        if not sample:
            raise ValueError("검색할 공용 벡터가 없습니다")
        hits = rag.search(conn, 0, sample["title"] + " " + sample["text"],
                          source_types=[sample["source_type"]], as_of=today, k=10)
        gate = rag.evidence_gate(hits, as_of=today, policy_question=False)
        if not any(e["document_id"] == sample["id"] and e.get("url")
                   for e in gate["evidence"].values()):
            raise ValueError("공용 문서 검색 또는 인용 실패")
        return sample["id"]


def cycle():
    from . import db, bootstrap as b, law_mcp

    today = datetime.now(KST).date()
    failed = False
    # 별도 연결에 세션 잠금을 보유한다. 수집 트랜잭션은 기존 풀을 사용한다.
    import psycopg
    from .config import settings
    with psycopg.connect(settings.database_url, autocommit=True) as guard:
        if not guard.execute("SELECT pg_try_advisory_lock(820173)").fetchone()[0]:
            log.info("다른 수집기 실행 중")
            return False
        for kind in ["initial", *SOURCES, "law", "index"]:
            name = "refresh:" + kind
            if kind in ("initial", "law"):
                if kind == "law" and not law_mcp.is_enabled():
                    continue
                if db.fetch_one("""SELECT 1 FROM ingest_jobs WHERE kind=%s AND status='done'
                    AND finished_at > now() - interval '23 hours'""", (name,)):
                    continue
            job = b._job(name, name, None)
            try:
                if kind == "index":
                    detail = f"공용 문서 #{check_index(today)} 벡터 검색 및 출처 확인 완료"
                    errors = 0
                else:
                    if kind == "initial":
                        count, errors = initial()
                    elif kind == "law":
                        count, errors = laws(today)
                    else:
                        count, errors = collect(kind, today)
                    label = "법령 조회 결과" if kind == "law" else "신규 문서"
                    detail = f"{label} {count}건, 실패 또는 결과 없음 {errors}건"
            except Exception as exc:
                log.exception("%s 실패", name)
                errors, detail = 1, type(exc).__name__ + " 수집 로그 확인"
            b._finish(job, "failed" if errors else "done", detail)
            log.info("%s %s", name, detail)
            failed |= bool(errors)
    return failed


def main():
    from . import db
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    db.open_pool()
    while True:
        try:
            failed = cycle()
        except Exception:
            log.exception("DB 연결 또는 회차 실패")
            if args.once:
                return 1
            time.sleep(60)
            continue
        if args.once:
            return int(failed)
        time.sleep(3 * 3600)


if __name__ == "__main__":
    raise SystemExit(main())
