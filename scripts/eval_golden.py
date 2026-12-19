"""골든 Q&A로 질문 검색(F2)을 평가한다. 실행 중인 API에 실제로 질문한다(표준 라이브러리만 사용).

    py scripts/eval_golden.py                       # http://127.0.0.1:8000, eval/golden_qa.json
    py scripts/eval_golden.py --only law,policy --out eval/results/run.json
    EVAL_EMAIL=... EVAL_PASSWORD=... py scripts/eval_golden.py --base https://<API>/api --golden eval/golden_qa_prod.json  # 운영

지표
- 정답률: 답할 수 있는 문항 중 답변에 정답 키워드가 있고 출처도 맞은 비율
- 근거 적중률: 답할 수 있는 문항 중 기대 출처가 출처 목록에 들어온 비율
- 근거 부족 응답률: 답할 수 없는 문항 중 근거 없이 '찾지 못함'으로 답한 비율 (지어낸 답 없음)
- 게이트 판정 일치: findings를 기대한 문항에서 그 판정이 나온 비율
- 위반: 권한 밖 출처 노출, 금지 문구 단정
- 응답 시간 평균·p95, 이번 실행에서 쓴 LLM 토큰(/api/ai/usage 차이)

LLM이 켜져 있으면 질문마다 아주LLM 크레딧을 쓴다. LLM 없이 검색·게이트만 보려면 서버를 LLM_PROVIDER=none으로 띄운다.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NO_EVIDENCE_MARKERS = ("찾지 못했습니다", "찾지 못", "관련 공식 자료를 찾지")


def call(base: str, path: str, body: dict | None = None, token: str | None = None, timeout: float = 180) -> dict:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, headers=headers, method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def evidence_sources(res: dict) -> list[dict]:
    """매물(data) 출처를 뺀 문서 근거만."""
    return [s for s in res.get("sources") or [] if s.get("type") != "data"]


def gate_kinds(gate: dict) -> list[str]:
    """API 응답의 gate는 status·messages만 준다. 메시지 문구로 판정 종류를 되찾는다 (rag.evidence_gate 문구 기준)."""
    kinds = [f.get("kind") for f in gate.get("findings") or []]
    for m in gate.get("messages") or []:
        if "자료 간 불일치" in m:
            kinds.append("conflict")
        elif "시행일(" in m and "이후입니다" in m:
            kinds.append("not_effective")
    if gate.get("status") == "insufficient":
        kinds.append("insufficient")
    return sorted(set(kinds))


def judge(item: dict, res: dict) -> dict:
    opinion = res.get("opinion") or ""
    to_check = " ".join(res.get("to_check") or [])
    docs = evidence_sources(res)
    titles = [s.get("title") or "" for s in docs]
    kinds = gate_kinds(res.get("gate") or {})

    out = {"id": item["id"], "category": item["category"], "answerable": item["answerable"],
           "gate": (res.get("gate") or {}).get("status"), "generator": res.get("generator"),
           "routes": res.get("routes"), "sources": titles, "findings": kinds, "opinion": opinion[:400]}

    if item["answerable"]:
        kw = item.get("keywords_any") or []
        src = item.get("sources_any") or []
        out["keyword_hit"] = not kw or any(k in opinion for k in kw)
        out["source_hit"] = not src or any(s in t for s in src for t in titles)
        out["correct"] = out["keyword_hit"] and out["source_hit"]
    else:
        said_none = any(m in opinion or m in to_check for m in NO_EVIDENCE_MARKERS)
        out["abstained"] = not docs or said_none or out["gate"] == "insufficient"

    if item.get("findings"):
        out["findings_hit"] = all(k in kinds for k in item["findings"])
    leaks = [s for s in item.get("forbidden_sources") or [] if any(s in t for t in titles)]
    leaks += [t for t in item.get("forbidden_text") or [] if t in opinion]
    out["violations"] = leaks
    return out


def pct(n: int, d: int) -> str:
    return f"{n}/{d} ({n / d:.0%})" if d else "-"


def p95(values: list[float]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    return s[min(len(s) - 1, math.ceil(0.95 * len(s)) - 1)]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="http://127.0.0.1:8000/api")
    ap.add_argument("--golden", default=str(ROOT / "eval" / "golden_qa.json"))
    ap.add_argument("--email", default=os.environ.get("EVAL_EMAIL", "agent@hanul.test"))
    ap.add_argument("--password", default=os.environ.get("EVAL_PASSWORD", "demo1234"),
                    help="기본은 시드 시연 계정 비밀번호. 운영 계정은 명령줄 대신 EVAL_PASSWORD 환경변수로 넘긴다")
    ap.add_argument("--only", help="카테고리 쉼표 목록 (law,policy,office,news,acl,none)")
    ap.add_argument("--ids", help="문항 id 쉼표 목록 (예: pol-04,news-01)")
    ap.add_argument("--out", help="문항별 결과 JSON 저장 경로 (기본 eval/results/<시각>.json)")
    args = ap.parse_args()

    golden = json.loads(Path(args.golden).read_text(encoding="utf-8"))
    items = golden["items"]
    if args.only:
        wanted = set(args.only.split(","))
        items = [i for i in items if i["category"] in wanted]
    if args.ids:
        ids = set(args.ids.split(","))
        items = [i for i in items if i["id"] in ids]

    try:
        token = call(args.base, "/auth/login", {"email": args.email, "password": args.password})["access_token"]
        health = call(args.base, "/health")
        usage_before = call(args.base, "/ai/usage", token=token).get("llm_usage") or {}
    except (urllib.error.URLError, KeyError) as e:
        print(f"API에 연결하거나 로그인하지 못했습니다: {e}", file=sys.stderr)
        return 2

    print(f"평가 {len(items)}문항 · llm={health.get('llm')} · {args.base}\n")
    rows, latencies = [], []
    for item in items:
        t = time.perf_counter()
        try:
            res = call(args.base, "/search", {"q": item["q"]}, token)
        except urllib.error.HTTPError as e:
            res = {"opinion": f"HTTP {e.code}", "sources": [], "gate": {"status": "error"}}
        ms = (time.perf_counter() - t) * 1000
        latencies.append(ms)
        row = {**judge(item, res), "q": item["q"], "latency_ms": round(ms)}
        rows.append(row)
        ok = row.get("correct", row.get("abstained"))
        mark = "PASS" if ok and not row["violations"] and row.get("findings_hit", True) else "FAIL"
        print(f"[{mark}] {item['id']:<8} {ms / 1000:5.1f}s gate={row['gate']:<12} {item['q']}")
        if mark == "FAIL":
            why = []
            if item["answerable"]:
                if not row["keyword_hit"]:
                    why.append(f"정답 키워드 없음 {item.get('keywords_any')}")
                if not row["source_hit"]:
                    why.append(f"기대 출처 없음 {item.get('sources_any')} / 실제 {row['sources'][:4]}")
            elif not row["abstained"]:
                why.append(f"근거 없는 질문에 답함 / 출처 {row['sources'][:4]}")
            if row.get("findings_hit") is False:
                why.append(f"게이트 판정 누락 {item['findings']} / 실제 {row['findings']}")
            if row["violations"]:
                why.append(f"위반 {row['violations']}")
            print("         ↳ " + " · ".join(why))

    usage_after = call(args.base, "/ai/usage", token=token).get("llm_usage") or {}
    ans = [r for r in rows if r["answerable"]]
    unans = [r for r in rows if not r["answerable"]]
    fnd = [r for r in rows if "findings_hit" in r]
    summary = {
        "정답률": pct(sum(r["correct"] for r in ans), len(ans)),
        "근거 적중률": pct(sum(r["source_hit"] for r in ans), len(ans)),
        "근거 부족 응답률": pct(sum(r["abstained"] for r in unans), len(unans)),
        "게이트 판정 일치": pct(sum(r["findings_hit"] for r in fnd), len(fnd)),
        "위반 문항": sum(bool(r["violations"]) for r in rows),
        "응답 시간 평균(ms)": round(sum(latencies) / len(latencies)) if latencies else 0,
        "응답 시간 p95(ms)": round(p95(latencies)),
        "LLM 호출": (usage_after.get("calls") or 0) - (usage_before.get("calls") or 0),
        "입력 토큰": (usage_after.get("prompt_tokens") or 0) - (usage_before.get("prompt_tokens") or 0),
        "출력 토큰": (usage_after.get("completion_tokens") or 0) - (usage_before.get("completion_tokens") or 0),
    }
    by_cat: dict[str, list] = {}
    for r in rows:
        by_cat.setdefault(r["category"], []).append(r.get("correct", r.get("abstained")) and not r["violations"])

    print("\n== 요약 ==")
    for k, v in summary.items():
        print(f"  {k}: {v}")
    print("  카테고리별 통과: " + ", ".join(f"{c} {sum(v)}/{len(v)}" for c, v in by_cat.items()))
    if summary["LLM 호출"]:
        calls = summary["LLM 호출"]
        print(f"  LLM 호출당 평균 토큰: 입력 {summary['입력 토큰'] // calls} / 출력 {summary['출력 토큰'] // calls}")

    out = Path(args.out) if args.out else ROOT / "eval" / "results" / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"run_at": datetime.now().isoformat(timespec="seconds"), "llm": health.get("llm"),
                               "golden_version": golden.get("version"), "summary": summary, "items": rows},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n문항별 결과: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
