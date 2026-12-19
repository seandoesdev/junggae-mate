"""운영 DB 초기 적재: 공용 문서(정책·보도자료)와 공공데이터를 설정 파일 하나로 채운다.

    docker compose exec app python -m app.manage bootstrap-public --config data/bootstrap/public.json

- 문서는 설정의 URL에서 받아 본문만 뽑아 공용(tenant 없음)으로 적재한다.
  받은 페이지의 공공누리 표시를 확인해 허용한 유형(기본: 제1유형 출처표시)만 넣는다.
  제4유형(변경금지)처럼 청크로 나눠 쓰면 안 되는 문서는 건너뛴다.
- 같은 내용은 rag.ingest_document가 해시로 걸러서 다시 실행해도 중복되지 않는다.
- 공공데이터(실거래가·전월세·단지·건축물대장·역)는 관리자 화면의 수집 버튼과 같은 함수를 쓴다.
- 작업마다 ingest_jobs에 기록해 관리자 화면 작업 목록에서 결과를 볼 수 있다.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

import httpx

from . import public_catalog, public_data, public_sources, rag
from .db import tx

USER_AGENT = "junggae-mate-bootstrap/1.0 (+public document ingest)"
FETCH_TIMEOUT = 30
MAX_DOC_BYTES = 15 * 1024 * 1024
DEFAULT_LICENSES = frozenset({"KOGL-1"})
_SOURCE_TYPES = {"law", "policy", "news"}

# 본문을 담는 요소의 class 이름 (정책브리핑 korea.kr 등). 없으면 페이지 전체 글자를 쓴다
_BODY_CLASSES = ("view_cont", "article_body", "article-body", "board_view", "bbs_view", "view_con")
_SKIP_TAGS = {"script", "style", "noscript", "nav", "header", "footer", "form", "button", "select"}
_BLOCK_TAGS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "table", "section", "article", "dd", "dt"}
_VOID = {"br", "img", "hr", "input", "meta", "link", "area", "base", "col", "embed", "source", "wbr"}
_KOGL = re.compile(r"공공누리\s*제\s*([1-4])\s*유형")


class _Extractor(HTMLParser):
    """본문 요소 안의 글자와 페이지 전체 글자를 따로 모은다."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.depth = 0          # 본문 요소 안에서의 깊이 (0이면 밖)
        self.body: list[str] = []
        self.all: list[str] = []
        self.found_body = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self.skip += 1
            return
        if tag in _VOID:
            if tag == "br":
                self._newline()
            return
        cls = (dict(attrs).get("class") or "").split()
        if self.depth:
            self.depth += 1
        elif not self.found_body and any(c in cls for c in _BODY_CLASSES):
            self.depth = 1
            self.found_body = True
        if tag in _BLOCK_TAGS:
            self._newline()

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self.skip = max(0, self.skip - 1)
            return
        if tag in _VOID:
            return
        if tag in _BLOCK_TAGS:
            self._newline()
        if self.depth:
            self.depth -= 1

    def _newline(self) -> None:
        for buf in (self.all, self.body if self.depth else None):
            if buf is not None and buf and buf[-1] != "\n":
                buf.append("\n")

    def handle_data(self, data: str) -> None:
        if self.skip or not data.strip():
            return
        self.all.append(data.strip() + " ")
        if self.depth:
            self.body.append(data.strip() + " ")


def _tidy(parts: list[str]) -> str:
    lines = [re.sub(r"\s+", " ", line).strip() for line in "".join(parts).split("\n")]
    return "\n".join(line for line in lines if line)


def extract_html(html: str) -> tuple[str, str]:
    """(본문, 페이지 전체 글자). 공공누리 표시는 보통 본문 밖에 있어 전체 글자에서 찾는다."""
    p = _Extractor()
    p.feed(html)
    whole = _tidy(p.all)
    return (_tidy(p.body) if p.found_body else whole), whole


def license_of(text: str) -> str | None:
    m = _KOGL.search(text)
    return f"KOGL-{m.group(1)}" if m else None


def html_title(html: str) -> str | None:
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    return unescape(re.sub(r"\s+", " ", m.group(1))).strip() if m else None


@dataclass
class FetchedDoc:
    text: str
    raw: bytes
    ext: str
    license: str | None
    page_title: str | None = None


def _http_get(url: str) -> httpx.Response:
    return httpx.get(url, timeout=FETCH_TIMEOUT, follow_redirects=True, headers={"User-Agent": USER_AGENT})


def fetch_document(url: str, get: Callable[[str], httpx.Response] = _http_get) -> FetchedDoc:
    """URL의 문서를 받아 본문을 돌려준다. PDF는 PyMuPDF로, HTML은 본문 요소에서 글자를 뽑는다."""
    if not url.startswith("https://"):
        raise ValueError("https 주소만 받습니다.")
    r = get(url)
    r.raise_for_status()
    raw = r.content
    if len(raw) > MAX_DOC_BYTES:
        raise ValueError(f"문서가 너무 큽니다({len(raw) // 1024 // 1024}MB).")
    if "pdf" in r.headers.get("content-type", "").lower() or raw[:5] == b"%PDF-":
        import fitz  # PyMuPDF

        from .chunking import pages_to_text
        with fitz.open(stream=raw, filetype="pdf") as pdf:
            text = pages_to_text([page.get_text() for page in pdf])
        return FetchedDoc(text=text, raw=raw, ext="pdf", license=license_of(text))
    html = r.text
    body, whole = extract_html(html)
    return FetchedDoc(text=body, raw=raw, ext="html", license=license_of(whole), page_title=html_title(html))


@dataclass
class DocEntry:
    url: str
    title: str
    source_type: str
    publisher: str
    published_at: date
    effective_date: date | None = None
    region: str | None = None
    facts: dict[str, Any] = field(default_factory=dict)


@dataclass
class Plan:
    documents: list[DocEntry]
    trades: dict[str, Any]
    rents: dict[str, Any]
    complexes: list[str]
    buildings: list[dict[str, str]]
    subway_stations: list[str]
    allowed_licenses: frozenset[str]


def _date(v: Any, key: str) -> date:
    try:
        return date.fromisoformat(str(v))
    except ValueError as e:
        raise ValueError(f"{key} 날짜 형식이 틀렸습니다(YYYY-MM-DD): {v}") from e


def load_plan(path: str | Path) -> Plan:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    docs = []
    for i, d in enumerate(data.get("documents", [])):
        where = f"documents[{i}]"
        missing = [k for k in ("url", "title", "source_type", "publisher", "published_at") if not d.get(k)]
        if missing:
            raise ValueError(f"{where}에 {', '.join(missing)} 항목이 없습니다.")
        if d["source_type"] not in _SOURCE_TYPES:
            raise ValueError(f"{where}.source_type은 {', '.join(sorted(_SOURCE_TYPES))} 중 하나여야 합니다.")
        docs.append(DocEntry(
            url=d["url"], title=d["title"].strip(), source_type=d["source_type"], publisher=d["publisher"].strip(),
            published_at=_date(d["published_at"], f"{where}.published_at"),
            effective_date=_date(d["effective_date"], f"{where}.effective_date") if d.get("effective_date") else None,
            region=d.get("region") or None, facts=d.get("facts") or {},
        ))
    pdata = data.get("public_data", {})
    for key in ("trades", "rents"):
        for code in (pdata.get(key) or {}).get("lawd_cd", []):
            if not re.fullmatch(r"\d{5}", str(code)):
                raise ValueError(f"public_data.{key}.lawd_cd는 5자리 숫자여야 합니다: {code}")
    return Plan(
        documents=docs,
        trades=pdata.get("trades") or {},
        rents=pdata.get("rents") or {},
        complexes=[str(c) for c in pdata.get("complexes", [])],
        buildings=list(pdata.get("buildings", [])),
        subway_stations=[str(s) for s in pdata.get("subway_stations", [])],
        allowed_licenses=frozenset(data.get("allowed_licenses") or DEFAULT_LICENSES),
    )


def recent_months(n: int, today: date | None = None) -> list[str]:
    """지난달부터 거꾸로 n개월 (YYYYMM). 이번 달은 신고 기한(30일)이 남아 자료가 덜 차 있어 뺀다."""
    today = today or date.today()
    y, m = today.year, today.month
    out = []
    for _ in range(n):
        m -= 1
        if m == 0:
            y, m = y - 1, 12
        out.append(f"{y}{m:02d}")
    return out


# ---------- 실행 ----------

def _job(kind: str, detail: str, tenant_id: int | None) -> int:
    with tx() as conn:
        return conn.execute(
            "INSERT INTO ingest_jobs (tenant_id, kind, status, detail) VALUES (%s,%s,'running',%s) RETURNING id",
            (tenant_id, kind, detail)).fetchone()["id"]


def _finish(job_id: int, status: str, detail: str) -> None:
    with tx() as conn:
        conn.execute("UPDATE ingest_jobs SET status=%s, detail=%s, finished_at=now() WHERE id=%s",
                     (status, detail[:500], job_id))


Report = Callable[[str], None]


def run_documents(plan: Plan, report: Report, *, tenant_id: int | None = None,
                  fetch: Callable[[str], FetchedDoc] = fetch_document) -> dict[str, int]:
    stats = {"created": 0, "existing": 0, "skipped": 0, "failed": 0}
    for d in plan.documents:
        job = _job("bootstrap:document", d.title, tenant_id)
        try:
            got = fetch(d.url)
            if got.license not in plan.allowed_licenses:
                msg = f"건너뜀: 라이선스 {got.license or '표시 없음'} (허용: {', '.join(sorted(plan.allowed_licenses))})"
                stats["skipped"] += 1
                _finish(job, "skipped", msg)
                report(f"  - {d.title}: {msg}")
                continue
            if len(got.text) < 200:
                raise ValueError(f"본문이 너무 짧습니다({len(got.text)}자). 주소나 페이지 구조를 확인하세요.")
            with tx() as conn:
                doc_id, created = rag.ingest_document(
                    conn, tenant_id=None, source_type=d.source_type, title=d.title, publisher=d.publisher,
                    published_at=d.published_at, effective_date=d.effective_date, region=d.region, url=d.url,
                    license=got.license, facts=d.facts, text=got.text, raw=got.raw, ext=got.ext)
            stats["created" if created else "existing"] += 1
            msg = f"문서 #{doc_id} {'신규' if created else '이미 있음'} ({len(got.text)}자, {got.license})"
            _finish(job, "done", msg)
            report(f"  + {d.title}: {msg}")
        except (httpx.HTTPError, ValueError) as e:
            stats["failed"] += 1
            _finish(job, "failed", str(e))
            report(f"  ! {d.title}: 실패 - {e}")
    return stats


def _collect(dataset_id: str, params: dict[str, str], label: str, tenant_id: int | None, report: Report,
             fetcher: Callable[..., list[dict]]) -> bool:
    job = _job(f"bootstrap:{dataset_id}", label, tenant_id)
    try:
        rows = fetcher(dataset_id, params)
        with tx() as conn:
            r = public_sources.collect_and_store(conn, dataset_id, params, fetcher=lambda *_: rows)
    except (public_sources.PublicSourceError, public_catalog.PublicDataError) as e:
        msg = ("공공데이터포털 일시 오류" if isinstance(e, public_catalog.PublicDataUnavailable)
               else public_catalog._redact(str(e)))
        _finish(job, "failed", msg)
        report(f"  ! {label}: 실패 - {msg}")
        return False
    msg = f"{r['received']}건 수신, {r['inserted']}건 신규, {r['updated']}건 갱신, {r['invalid']}건 제외"
    _finish(job, "done", msg)
    report(f"  + {label}: {msg}")
    return True


def run_public_data(plan: Plan, report: Report, *, tenant_id: int | None = None, today: date | None = None,
                    fetch_trades: Callable[[str, str], list[dict]] = public_data.fetch_trades,
                    fetcher: Callable[..., list[dict]] = public_catalog.fetch_dataset) -> dict[str, int]:
    result = {"ok": 0, "failed": 0}

    def tally(success: bool) -> None:
        result["ok" if success else "failed"] += 1

    for code in plan.trades.get("lawd_cd", []):
        for ym in recent_months(int(plan.trades.get("months", 3)), today):
            label = f"실거래가 {code}/{ym}"
            job = _job("bootstrap:trades", label, tenant_id)
            try:
                rows = fetch_trades(code, ym)
                with tx() as conn:
                    n = public_data.store_trades(conn, rows)
                _finish(job, "done", f"{len(rows)}건 수신, {n}건 신규 저장")
                report(f"  + {label}: {len(rows)}건 수신, {n}건 신규")
                tally(True)
            except public_data.ExternalUnavailable:
                _finish(job, "failed", public_data.TRADE_UNAVAILABLE_MESSAGE)
                report(f"  ! {label}: 실패 - {public_data.TRADE_UNAVAILABLE_MESSAGE}")
                tally(False)

    for code in plan.rents.get("lawd_cd", []):
        for ym in recent_months(int(plan.rents.get("months", 3)), today):
            tally(_collect(public_sources.RENT_DATASET, {"LAWD_CD": code, "DEAL_YMD": ym},
                           f"전월세 {code}/{ym}", tenant_id, report, fetcher))
    for kapt in plan.complexes:
        tally(_collect(public_sources.KAPT_DATASET, {"kaptCode": kapt}, f"단지 {kapt}", tenant_id, report, fetcher))
    for b in plan.buildings:
        params = {"sigunguCd": str(b["sigungu_cd"]), "bjdongCd": str(b["bjdong_cd"])}
        tally(_collect(public_sources.BUILDING_DATASET, params,
                       f"건축물대장 {params['sigunguCd']}/{params['bjdongCd']}", tenant_id, report, fetcher))
    for name in plan.subway_stations:
        tally(_collect(public_sources.SUBWAY_DATASET, {"subwayStationName": name}, f"역 {name}",
                       tenant_id, report, fetcher))
    return result
