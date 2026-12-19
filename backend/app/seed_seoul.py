"""시연용 서울 전역 샘플 매물. seed-demo가 사무소에 넣는다.

25개 구의 실제 지하철역 좌표를 기준으로 역마다 매매 2건 + 전월세 1건을 역에서 150~700m 떨어진 곳에 둔다.
단지 이름은 가상이며 설명에 '시연용 샘플'을 붙인다. 가격은 구별 전용 ㎡당 시세 수준(만원)에 면적과 ±15%를 곱해 만든다.
같은 사무소에는 같은 매물이 나오도록 사무소 id로 난수를 고정한다.
"""
from __future__ import annotations

import math
import random
from datetime import date, timedelta

SOURCE = "중개사 직접 등록 (샘플)"
LABEL_PREFIX = "S"

# 구 → [(역 이름, 위도, 경도)]
STATIONS: dict[str, list[tuple[str, float, float]]] = {
    "종로구": [("광화문역", 37.5710, 126.9768), ("혜화역", 37.5822, 127.0019)],
    "중구": [("시청역", 37.5657, 126.9769), ("충무로역", 37.5612, 126.9943)],
    "용산구": [("용산역", 37.5299, 126.9648), ("이촌역", 37.5222, 126.9743)],
    "성동구": [("왕십리역", 37.5612, 127.0371), ("옥수역", 37.5406, 127.0175)],
    "광진구": [("건대입구역", 37.5404, 127.0692), ("구의역", 37.5370, 127.0857)],
    "동대문구": [("청량리역", 37.5803, 127.0469), ("회기역", 37.5898, 127.0579)],
    "중랑구": [("상봉역", 37.5966, 127.0855), ("중화역", 37.6026, 127.0794)],
    "성북구": [("성신여대입구역", 37.5926, 127.0164), ("길음역", 37.6034, 127.0251)],
    "강북구": [("미아사거리역", 37.6131, 127.0300), ("수유역", 37.6380, 127.0257)],
    "도봉구": [("창동역", 37.6531, 127.0477), ("쌍문역", 37.6486, 127.0346)],
    "노원구": [("노원역", 37.6551, 127.0613), ("중계역", 37.6448, 127.0640)],
    "은평구": [("연신내역", 37.6190, 126.9210), ("불광역", 37.6104, 126.9298)],
    "서대문구": [("신촌역", 37.5552, 126.9369), ("홍제역", 37.5890, 126.9437)],
    "마포구": [("디지털미디어시티역", 37.5770, 126.8999), ("합정역", 37.5496, 126.9139)],
    "양천구": [("오목교역", 37.5244, 126.8750), ("목동역", 37.5260, 126.8648)],
    "강서구": [("마곡나루역", 37.5667, 126.8272), ("발산역", 37.5585, 126.8376)],
    "구로구": [("신도림역", 37.5089, 126.8913), ("구로디지털단지역", 37.4852, 126.9014)],
    "금천구": [("가산디지털단지역", 37.4816, 126.8826), ("독산역", 37.4660, 126.8894)],
    "영등포구": [("여의도역", 37.5216, 126.9243), ("영등포구청역", 37.5249, 126.8960)],
    "동작구": [("노량진역", 37.5139, 126.9426), ("사당역", 37.4766, 126.9816)],
    "관악구": [("서울대입구역", 37.4812, 126.9527), ("봉천역", 37.4825, 126.9417)],
    "서초구": [("강남역", 37.4979, 127.0276), ("고속터미널역", 37.5049, 127.0049)],
    "강남구": [("삼성역", 37.5088, 127.0631), ("대치역", 37.4946, 127.0634), ("압구정역", 37.5271, 127.0284)],
    "송파구": [("잠실역", 37.5133, 127.1002), ("가락시장역", 37.4926, 127.1182)],
    "강동구": [("천호역", 37.5385, 127.1238), ("고덕역", 37.5550, 127.1543)],
}

# 구별 아파트 전용 ㎡당 매매 시세 수준 (만원). 시연용 근사값
PRICE_PER_M2 = {
    "강남구": 2300, "서초구": 2200, "용산구": 1900, "송파구": 1800, "성동구": 1500, "마포구": 1400,
    "양천구": 1350, "광진구": 1300, "영등포구": 1300, "동작구": 1250, "강동구": 1250, "중구": 1250,
    "종로구": 1200, "서대문구": 1050, "동대문구": 1000, "강서구": 1000, "성북구": 950, "은평구": 900,
    "구로구": 850, "관악구": 850, "금천구": 750, "중랑구": 750, "강북구": 750, "노원구": 750, "도봉구": 700,
}

# 위치와 어긋나는 뜻(강·호수 조망 등)이 없는 이름만 쓴다
SUFFIXES = ("파크뷰", "센트럴", "숲속마을", "하이츠", "그린빌", "스카이", "프라임", "한빛",
            "푸른마을", "은행나무", "해오름", "시티", "더힐", "새솔", "미래")
AREAS = ((49.9, 2, 1), (59.9, 3, 2), (59.9, 3, 2), (74.9, 3, 2), (84.9, 3, 2), (84.9, 3, 2), (114.9, 4, 2))
FACINGS = ("남향", "남동향", "남서향", "동향")
NOTES = ("역까지 평지, 초등학교 도보권.", "올수리 완료, 바로 입주 가능.", "단지 내 공원과 커뮤니티 시설.",
         "고층 조망, 일조 좋음.", "주차 세대당 1.2대, 관리 양호.", "대단지, 학원가 인접.",
         "융자 없음(등기 확인 필요).", "저층이지만 정원 조망, 소음 적음.")


def _round(manwon: float, step: int = 500) -> int:
    return max(step, int(round(manwon / step)) * step)


def _offset(lat: float, lng: float, rng: random.Random) -> tuple[float, float, float]:
    """역에서 150~700m 떨어진 임의 지점과 그 거리(m)"""
    dist = rng.uniform(150, 700)
    bearing = rng.uniform(0, 2 * math.pi)
    dlat = dist * math.cos(bearing) / 111_320
    dlng = dist * math.sin(bearing) / (111_320 * math.cos(math.radians(lat)))
    return round(lat + dlat, 6), round(lng + dlng, 6), dist


def build(tenant_id: int) -> list[dict]:
    """사무소마다 같은 결과가 나오는 샘플 매물 목록 (DB에 넣기 전 값)"""
    rng = random.Random(f"seoul-demo-{tenant_id}")
    rows: list[dict] = []
    start = date(2026, 9, 1)
    for gu, stations in STATIONS.items():
        per_m2 = PRICE_PER_M2[gu]
        for station, slat, slng in stations:
            stem = station.removesuffix("역")
            names = rng.sample(SUFFIXES, 3)
            for k, deal in enumerate(("sale", "sale", rng.choice(("jeonse", "jeonse", "monthly")))):
                lat, lng, dist = _offset(slat, slng, rng)
                area, rooms, baths = rng.choice(AREAS)
                ptype = "apartment"
                if deal != "sale" and rng.random() < 0.4:
                    ptype = rng.choice(("officetel", "villa"))
                    area, rooms, baths = (rng.choice((24.9, 33.0)), 1, 1) if ptype == "officetel" else (rng.choice((42.0, 49.5, 59.0)), 2, 1)
                factor = {"apartment": 1.0, "officetel": 0.75, "villa": 0.55}[ptype]
                sale = _round(per_m2 * area * factor * rng.uniform(0.85, 1.15))
                top = rng.randint(4, 5) if ptype == "villa" else rng.randint(12, 35)  # 빌라(다세대)는 4~5층
                cx = f"{stem}{names[k]}"
                kind = {"apartment": "", "officetel": " 오피스텔", "villa": " 빌라"}[ptype]
                row = {
                    "title": f"{cx}{kind} {round(area)}", "property_type": ptype, "complex_name": cx,
                    "address": f"서울 {gu} {station} 인근", "district": gu, "area_m2": area,
                    "supply_m2": round(area * rng.uniform(1.28, 1.36), 1), "rooms": rooms, "baths": baths,
                    "floor": f"{rng.randint(2, top)}/{top}층", "facing": rng.choice(FACINGS),
                    "station": station, "station_walk_min": max(2, math.ceil(dist * 1.3 / 80)),
                    "park_walk_min": rng.randint(3, 15), "lat": lat, "lng": lng,
                    "maintenance_fee": max(5, round(area * rng.uniform(0.22, 0.32))),
                    "move_in": rng.choice(("즉시", "협의", "2027-02 이후", "2027-03 이후")),
                    "price": None, "jeonse_deposit": None, "monthly_deposit": None, "monthly_rent": None,
                    "created": start + timedelta(days=rng.randint(0, 105)), "history": [],
                }
                if deal == "sale":
                    row["price"] = sale
                    if rng.random() < 0.25:  # 호가를 한 번 내린 매물
                        row["history"] = [(_round(sale * rng.uniform(1.03, 1.07)), row["created"])]
                    label_kind = "매매"
                elif deal == "jeonse":
                    row["jeonse_deposit"] = _round(sale * rng.uniform(0.5, 0.62))
                    label_kind = "전세"
                else:
                    deposit = _round(sale * rng.uniform(0.1, 0.2), 1000)
                    rest = sale * 0.55 - deposit
                    row["monthly_deposit"] = deposit
                    row["monthly_rent"] = max(40, int(round(rest * 0.05 / 12 / 5)) * 5)
                    label_kind = "월세"
                row["description"] = f"{label_kind}. {rng.choice(NOTES)} (시연용 샘플 매물)"
                rows.append(row)
    for i, row in enumerate(rows, 1):
        row["label"] = f"{LABEL_PREFIX}{i}"
    return rows


def insert(conn, tenant_id: int, agent_ids: list[int]) -> int:
    """사무소에 서울 전역 샘플 매물을 넣는다. 이미 넣었으면 0. 담당은 사무소 계정에 돌아가며 나눈다."""
    if conn.execute("SELECT 1 FROM listings WHERE tenant_id = %s AND source = %s AND label = %s LIMIT 1",
                    (tenant_id, SOURCE, f"{LABEL_PREFIX}1")).fetchone():
        return 0
    rows = build(tenant_id)
    for i, r in enumerate(rows):
        lid = conn.execute(
            """INSERT INTO listings (tenant_id, agent_id, label, title, property_type, complex_name, address, district,
                                     price, jeonse_deposit, monthly_deposit, monthly_rent, area_m2, supply_m2, rooms, baths,
                                     floor, facing, station, station_walk_min, park_walk_min, lat, lng, maintenance_fee,
                                     move_in, description, source, source_date, created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                       %s::date + time '10:00' AT TIME ZONE 'Asia/Seoul') RETURNING id""",
            (tenant_id, agent_ids[i % len(agent_ids)], r["label"], r["title"], r["property_type"], r["complex_name"],
             r["address"], r["district"], r["price"], r["jeonse_deposit"], r["monthly_deposit"], r["monthly_rent"],
             r["area_m2"], r["supply_m2"], r["rooms"], r["baths"], r["floor"], r["facing"], r["station"],
             r["station_walk_min"], r["park_walk_min"], r["lat"], r["lng"], r["maintenance_fee"], r["move_in"],
             r["description"], SOURCE, r["created"], r["created"]),
        ).fetchone()["id"]
        if r["price"] is not None:
            # 내린 매물은 등록가 → 2주 뒤 현재가
            now_at = r["created"] + timedelta(days=14) if r["history"] else r["created"]
            for p, at in r["history"] + [(r["price"], now_at)]:
                conn.execute("INSERT INTO listing_price_history (listing_id, price, changed_at) VALUES (%s,%s,%s)",
                             (lid, p, at))
    return len(rows)


# 서울 전역 샘플 고객과 거래. 거래 화면(소개 → 방문 → 협의 → 계약 → 완료)에 마포구 밖 매물도 보이게 한다.
# 고객 이름·연락처는 가상이다. 조건(예산·면적·도보)은 그 고객에게 묶인 매물 값으로 맞춘다.
CUSTOMERS = [  # 이름, 연락처(가림), 찾는 구, 거래 종류, 바라는 점
    ("서지우", "010-****-3108", "강남구", "아파트 매수", ["학원가", "역세권"]),
    ("문태오", "010-****-6625", "송파구", "아파트 매수", ["공원"]),
    ("배수아", "010-****-4471", "성동구", "아파트 매수", ["역세권", "신축"]),
    ("임도윤", "010-****-9032", "노원구", "아파트 매수", ["통학", "조용한 주거지"]),
    ("조은서", "010-****-2759", "은평구", "아파트 매수", ["공원"]),
    ("신하린", "010-****-5186", "영등포구", "전세", ["역세권"]),
    ("권시우", "010-****-7340", "서초구", "전세", ["통학"]),
    ("장우진", "010-****-8813", "관악구", "월세", ["역세권"]),
]
# 고객마다 매물 두 건까지 묶는다: (단계, 다음 할 일 또는 무산 사유, 단계 바뀐 날)
DEAL_STEPS = [
    [("nego", "매도인에게 가격 조정안 전달", "2026-12-15"), ("dropped", "주차 대수 부족", "2026-12-03")],
    [("contract", "12/28 중도금", "2026-12-10"), ("intro", "평면도 전달", "2026-12-16")],
    [("visit", "주말 오전 방문", "2026-12-14"), ("intro", "관심 여부 전화 확인", "2026-12-17")],
    [("done", "12/12 잔금 완료", "2026-12-12")],
    [("intro", "단지 사진 전달", "2026-12-17"), ("visit", "평일 저녁 방문", "2026-12-13")],
    [("nego", "보증금·입주일 조율", "2026-12-11"), ("dropped", "보증금 한도 초과", "2026-12-05")],
    [("visit", "학교 동선 함께 확인", "2026-12-15")],
    [("contract", "1/5 입주", "2026-12-09"), ("intro", "관리비 내역 전달", "2026-12-16")],
]
_MODE = {"아파트 매수": "sale", "전세": "jeonse", "월세": "monthly"}


def _mode_of(r: dict) -> str:
    return "sale" if r["price"] is not None else "jeonse" if r["jeonse_deposit"] is not None else "monthly"


def _pick(rows: list[dict], gu: str, mode: str, n: int) -> list[dict]:
    """찾는 구에서 그 거래 종류 매물을 고른다. 없으면 같은 종류가 있는 가장 가까운 순서의 구에서 고른다"""
    def ok(r):
        return _mode_of(r) == mode and (mode != "sale" or r["property_type"] == "apartment")
    same = [r for r in rows if r["district"] == gu and ok(r)]
    if len(same) < n:
        same += [r for r in rows if r["district"] != gu and ok(r)][: n - len(same)]
    return same[:n]


def insert_deals(conn, tenant_id: int) -> int:
    """서울 전역 샘플 매물에 샘플 고객과 거래·상담 기록을 넣는다. 이미 넣었거나 서울 매물이 없으면 0"""
    if conn.execute("SELECT 1 FROM customers WHERE tenant_id = %s AND name = %s LIMIT 1",
                    (tenant_id, CUSTOMERS[0][0])).fetchone():
        return 0
    have = {r["label"]: r for r in conn.execute(
        "SELECT id, label, agent_id FROM listings WHERE tenant_id = %s AND source = %s AND label LIKE %s",
        (tenant_id, SOURCE, LABEL_PREFIX + "%")).fetchall()}
    if not have:
        return 0
    rows = [r for r in build(tenant_id) if r["label"] in have]
    made = 0
    for (name, phone, gu, deal_type, prefs), steps in zip(CUSTOMERS, DEAL_STEPS):
        mode = _MODE[deal_type]
        picks = _pick(rows, gu, mode, len(steps))
        if not picks:
            continue
        gu = picks[0]["district"]  # 찾는 구에 맞는 매물이 없어 옆 구에서 골랐으면 고객 조건도 그 구로 맞춘다
        agent = have[picks[0]["label"]]["agent_id"]
        money = [r["price"] or r["jeonse_deposit"] or r["monthly_deposit"] for r in picks]
        budget = _round(max(money) * 1.05, 1000)
        rent_max = max(r["monthly_rent"] for r in picks) + 10 if mode == "monthly" else None
        area_min = int(min(r["area_m2"] for r in picks) // 5 * 5)
        walk = max(r["station_walk_min"] for r in picks) + 3
        cid = conn.execute(
            """INSERT INTO customers (tenant_id, agent_id, name, deal_type, phone, budget_max, monthly_rent_max, area_min,
                                      district, station_walk_max, preferences, privacy_consent_at, created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'2026-11-20 10:00+09','2026-11-20 10:00+09') RETURNING id""",
            (tenant_id, agent, name, deal_type, phone, budget, rent_max, area_min, gu, walk, prefs)).fetchone()["id"]
        for r, (stage, note, changed) in zip(picks, steps):
            dropped = stage == "dropped"
            did = conn.execute(
                """INSERT INTO deals (tenant_id, listing_id, customer_id, agent_id, stage, next_action, dropped_reason,
                                      stage_changed_at, created_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'2026-11-25 10:00+09') RETURNING id""",
                (tenant_id, have[r["label"]]["id"], cid, agent, stage, None if dropped else note,
                 note if dropped else None, f"{changed} 10:00+09")).fetchone()["id"]
            conn.execute("INSERT INTO deal_events (deal_id, from_stage, to_stage, user_id, at) VALUES (%s, NULL, %s, %s, %s)",
                         (did, stage, agent, f"{changed} 10:00+09"))
            made += 1
        cond = f"예산 {budget / 10000:g}억" if budget >= 10000 else f"보증금 {budget:,}만원"
        if rent_max:
            cond += f"·월세 {rent_max}만원"
        conn.execute("INSERT INTO activities (customer_id, user_id, text, at) VALUES (%s,%s,%s,'2026-11-20 14:00+09')",
                     (cid, agent, f"1차 상담. {gu} {deal_type}, {cond} 이내, 전용 {area_min}㎡ 이상, 역 도보 {walk}분 이내"))
        conn.execute("INSERT INTO activities (customer_id, user_id, text, at) VALUES (%s,%s,%s,%s)",
                     (cid, agent, f"{picks[0]['title']} 소개", f"{steps[0][2]} 10:00+09"))
    return made
