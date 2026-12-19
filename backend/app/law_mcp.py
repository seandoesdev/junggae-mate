"""법제처 공식 법령 MCP(https://www.law.go.kr/lawmcp) 클라이언트. 백엔드가 직접 부른다.

LLM이 도구를 고르게 하지 않고 코드가 정한 순서로 부른다: 상황 검색 → 조문 전문 → 시행 예정 개정.
받은 조문은 공용(tenant 없음) 법령 문서로 저장해 기존 근거 경로(근거 게이트·출처 id 검증·출처 원문 보기)를
그대로 탄다. 같은 조문은 내용 해시로 한 번만 저장된다.

- 인증키가 필요 없는 읽기 전용 서버다. 법제처 REST API(LAW_GO_KR_OC) 승인과 무관하다.
- 질문에서 전화번호·이메일은 지우고 보낸다. 고객 이름이나 조건은 질문 검색 단계에서 이미 넣지 않는다.
- 서버가 느리거나 오류면 빈 목록을 돌려주고 잠시 부르지 않는다(회로 차단). 답변은 DB 문서만으로 계속된다.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from typing import Any

import httpx
import psycopg

from . import rag
from .config import settings

log = logging.getLogger("mate.law_mcp")

PUBLISHER = "법제처 국가법령정보센터"
LICENSE = "법제처 국가법령정보 (공공저작물)"
TOP_WINDOW = 5            # 상황 검색 결과 중 살펴볼 상위 건수
MAX_ARTICLES = 3          # 질문 하나에 붙일 조문 수
# 중개 실무에서 근거로 쓰는 법령만 받는다. 의미검색이 단어만 겹친 다른 분야 법(가축전염병 예방법 등)을
# 1위로 돌려주면 그 조문이 공용 문서로 저장돼 자료실과 답변에 섞이기 때문
DOMAIN_LAW_RE = re.compile(
    "부동산|주택|임대|중개|민법|건축|토지|도시|주거|정비|택지|등기|공시|집합건물|지방세|소득세|종합부동산세|전세")


def is_domain_law(name: str | None) -> bool:
    return bool(name) and bool(DOMAIN_LAW_RE.search(name))
_CACHE_TTL = 6 * 3600     # 같은 질문의 상황 검색 결과 보관 시간 (초)
_COOLDOWN = 60            # 실패 후 다시 부르기까지 기다리는 시간 (초)

_PHONE = re.compile(r"(?:\+?82[-\s]?)?0\d{1,2}[-\s.]?\d{3,4}[-\s.]?\d{4}")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


class LawMCPError(RuntimeError):
    pass


_lock = threading.Lock()
_cache: dict[str, tuple[float, list[dict]]] = {}
_down_until = 0.0
_rpc_id = 0


def is_enabled() -> bool:
    return settings.law_mcp_enabled and bool(settings.law_mcp_url)


def scrub(query: str) -> str:
    """외부로 보내기 전에 질문에서 연락처를 지운다."""
    return _EMAIL.sub(" ", _PHONE.sub(" ", query)).strip()


def call_tool(name: str, arguments: dict[str, Any]) -> dict:
    """MCP tools/call 한 번. 도구 결과(text 안의 JSON)를 dict로 돌려준다."""
    global _rpc_id
    with _lock:
        _rpc_id += 1
        rid = _rpc_id
    payload = {"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    try:
        resp = httpx.post(settings.law_mcp_url, json=payload, timeout=settings.external_timeout,
                          headers={"Accept": "application/json, text/event-stream"})
        resp.raise_for_status()
    except httpx.HTTPError as e:
        raise LawMCPError(f"법령 MCP 호출 실패({name}): {e.__class__.__name__}") from e
    body = _parse_body(resp)
    if "error" in body:
        raise LawMCPError(f"법령 MCP 오류({name}): {body['error'].get('message', '')}")
    result = body.get("result") or {}
    text = "".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
    if result.get("isError"):
        raise LawMCPError(f"법령 MCP 도구 오류({name}): {text[:200]}")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise LawMCPError(f"법령 MCP 응답 형식 오류({name})") from e


def _parse_body(resp: httpx.Response) -> dict:
    """JSON 응답과 SSE(text/event-stream) 응답을 모두 받는다."""
    if "text/event-stream" in resp.headers.get("content-type", ""):
        data = [line[5:].strip() for line in resp.text.splitlines() if line.startswith("data:")]
        if not data:
            raise LawMCPError("법령 MCP 응답이 비어 있습니다.")
        return json.loads(data[-1])
    return resp.json()


def _ymd(value: str | None) -> date | None:
    try:
        return datetime.strptime(str(value), "%Y%m%d").date() if value else None
    except ValueError:
        return None


def article_text(art: dict) -> str:
    """get_article 응답(본문·항·호·목)을 사람이 읽는 조문 한 덩어리로 편다."""
    lines = [art.get("본문") or f"{art.get('조문', '')}({art.get('제목', '')})"]
    for hang in art.get("항") or []:
        lines.append(hang.get("내용", ""))
        for ho in hang.get("호") or []:
            lines.append(ho.get("내용", ""))
            lines.extend(mok.get("내용", "") for mok in ho.get("목") or [])
    return "\n".join(x.strip() for x in lines if x and x.strip())


def situation(query: str) -> list[dict]:
    """상황 검색 결과 중 질문과 관련 있는 조문만 고른다.

    MCP의 의미검색 1위를 기준으로 삼고, 상위 TOP_WINDOW건 안에서 같은 법령의 조문만 더한다.
    (단어만 겹친 다른 법령 조문이 섞여 나오기 때문. 우리 해싱 임베딩은 법령 문장의 관련도를 가르기에 약해 쓰지 않는다)
    """
    key = scrub(query)
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < _CACHE_TTL:
            return hit[1]
    rows = call_tool("search_situation", {"query": key}).get("결과") or []
    picked, seen = [], set()
    for r in rows[:TOP_WINDOW]:
        excerpt = r.get("발췌") or ""
        ident = (r.get("law_id"), r.get("조문번호"), r.get("가지번호") or "")
        if not r.get("law_id") or not r.get("조문번호") or ident in seen or "삭제" in excerpt[:40]:
            continue
        if not is_domain_law(r.get("법령명")):
            continue
        if picked and r["law_id"] != picked[0]["law_id"]:
            continue
        seen.add(ident)
        picked.append(r)
        if len(picked) >= MAX_ARTICLES:
            break
    with _lock:
        _cache[key] = (now, picked)
    return picked


def _article(row: dict) -> dict:
    args: dict[str, Any] = {"law_id": row["law_id"], "no": int(row["조문번호"])}
    if row.get("가지번호"):
        args["branch"] = str(row["가지번호"])
    return call_tool("get_article", args)  # mst·ef_yd 없이 부르면 현행 시행본


_REF_RE = re.compile(r"제(\d+)조(?:의(\d+))?")
MAX_REFERENCED = 2


def _referenced(row: dict, text: str, have: set) -> list[dict]:
    """1위 조문이 같은 법의 다른 조문을 가리키면(예: '제7조의 범위에서') 그 조문도 근거로 가져온다.
    검색 순위가 흔들려 핵심 조문(증액 한도 등)이 빠지는 일을 막는다. 다른 법령(「민법」 제…)·시행령(영 제…)은 따라가지 않는다."""
    out = []
    for m in _REF_RE.finditer(text):
        before = text[max(0, m.start() - 3):m.start()]
        if "」" in before or before.endswith(("영 ", "영", "규칙 ")):
            continue
        ident = (row["law_id"], m.group(1), m.group(2) or "")
        if ident in have:
            continue
        have.add(ident)
        out.append({"law_id": row["law_id"], "조문번호": m.group(1), "가지번호": m.group(2) or "",
                    "법령명": row.get("법령명", ""), "조문": m.group(0)})
        if len(out) >= MAX_REFERENCED:
            break
    return out


def _upcoming(law_id: str) -> dict:
    return call_tool("get_upcoming_changes", {"law_id": law_id})


def _cited(changed: dict, art_label: str) -> bool:
    """시행 예정 변경조문이 우리가 인용한 조문(예: '제3조')인지. '제3조의2'는 다른 조문이다."""
    head = str(changed.get("조문", ""))
    return head == art_label or head.startswith(art_label + "(")


def _store(conn, *, title: str, text: str, published: date, effective: date | None, url: str | None,
           law_id: str, location: str) -> dict | None:
    # facts는 근거 게이트가 '사실 키 → {value, label}'로 읽으므로 출처 메타데이터를 넣지 않는다
    try:
        with conn.transaction():  # savepoint: 동시에 같은 조문을 저장해 충돌해도 질문 처리 트랜잭션은 살린다
            doc_id, _ = rag.ingest_document(
                conn, tenant_id=None, source_type="law", title=title, publisher=PUBLISHER, published_at=published,
                effective_date=effective, url=url, license=LICENSE, text=text, ext="txt")
    except psycopg.errors.UniqueViolation:
        doc_id, _ = rag.ingest_document(
            conn, tenant_id=None, source_type="law", title=title, publisher=PUBLISHER, published_at=published,
            effective_date=effective, url=url, license=LICENSE, text=text, ext="txt")
    log.info("법령 MCP 조문 근거: law_id=%s %s → document %s", law_id, location, doc_id)
    return conn.execute(
        """SELECT c.id, c.document_id, c.location, c.text, d.title, d.publisher, d.source_type, d.published_at,
                  d.effective_date, d.region, d.url, '{}'::jsonb AS facts
           FROM chunks c JOIN documents d ON d.id = c.document_id WHERE c.document_id = %s ORDER BY c.ord LIMIT 1""",
        (doc_id,)).fetchone()


def fetch_hits(conn, query: str, *, as_of: date) -> list[dict]:
    """질문에 맞는 현행 조문(+ 그 조문의 시행 예정 개정)을 근거 검색 결과(rag.search와 같은 모양)로 돌려준다.

    실패하면 빈 목록. 근거 게이트는 이 결과를 DB 검색 결과와 똑같이 판정한다(시행 예정 → not_effective).
    """
    global _down_until
    if not is_enabled() or time.time() < _down_until or not scrub(query):
        return []
    try:
        rows = situation(query)
        if not rows:
            return []
        with ThreadPoolExecutor(max_workers=4) as ex:
            arts = list(ex.map(_article, rows))
            have = {(r["law_id"], str(r["조문번호"]), str(r.get("가지번호") or "")) for r in rows}
            refs = _referenced(rows[0], article_text(arts[0]), have) if arts and arts[0] else []
            if refs:
                rows = rows + refs
                arts = arts + list(ex.map(_article, refs))
            law_ids = list(dict.fromkeys(r["law_id"] for r in rows))
            upcoming = dict(zip(law_ids, ex.map(_upcoming, law_ids)))
    except (LawMCPError, httpx.HTTPError, ValueError, KeyError) as e:
        _down_until = time.time() + _COOLDOWN
        log.warning("법령 MCP를 건너뜁니다 (%ds): %s", _COOLDOWN, e)
        return []

    hits: list[dict] = []
    for rank, (row, art) in enumerate(zip(rows, arts)):
        text = article_text(art)
        name = art.get("법령명") or row.get("법령명", "")
        if not text or "삭제" in text[:60] or art.get("법령명_주의") or not is_domain_law(name):
            continue
        label = art.get("조문") or row.get("조문", "")
        eff = _ymd(art.get("시행일자")) or _ymd(row.get("시행일자"))
        hit = _store(conn, title=f"{name} {label}({art.get('제목') or row.get('조문제목', '')})", text=text,
                     published=min(eff, as_of) if eff else as_of, effective=eff, url=art.get("출처"),
                     law_id=row["law_id"], location=label)
        if hit:
            # MCP가 고른 순서를 점수로: DB 검색 점수(대개 0.1~0.6)와 섞여도 공식 조문이 앞에 오도록
            hit["score"] = round(0.7 - 0.05 * rank, 4)
            hits.append(hit)
        up = upcoming.get(row["law_id"]) or {}
        for changed in (up.get("대비") or {}).get("변경조문") or []:
            if not _cited(changed, label) or not changed.get("신"):
                continue
            target = up.get("대상") or {}
            eff_new, promulgated = _ymd(target.get("시행일자")), _ymd(target.get("공포일자"))
            if not eff_new or eff_new <= as_of:
                continue
            pending = _store(conn, title=f"{name} {label} 개정({eff_new} 시행 예정)", text=changed["신"],
                             published=min(promulgated or as_of, as_of), effective=eff_new,
                             url=up.get("출처") or art.get("출처"), law_id=row["law_id"], location=f"{label} (시행 예정)")
            if pending:
                pending["score"] = round(0.65 - 0.05 * rank, 4)
                hits.append(pending)
    return hits
