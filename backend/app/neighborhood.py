"""개발용 하늘 사무소 전용. docker compose exec app python -m app.neighborhood
가상 단지와 상담 사례이며 연락처, 실거래가, 공용 근거는 생성하지 않는다.
"""
import random
from datetime import datetime, timedelta, timezone

SOURCE = "가상 상담 사례 v1"
# 구, 동, 역, 지도 중심, 전용 59 매매 기준액(시나리오용 만원)
AREAS = [
    ("마포구", "공덕동", "공덕", 37.544, 126.952, 148000),
    ("마포구", "아현동", "애오개", 37.553, 126.957, 154000),
    ("마포구", "망원동", "망원", 37.556, 126.910, 103000),
    ("마포구", "상암동", "디지털미디어시티", 37.577, 126.900, 118000),
    ("서대문구", "북아현동", "아현", 37.557, 126.956, 139000),
    ("서대문구", "홍제동", "홍제", 37.589, 126.944, 93000),
    ("은평구", "녹번동", "녹번", 37.601, 126.935, 97000),
    ("은평구", "불광동", "불광", 37.611, 126.930, 87000),
    ("영등포구", "당산동", "당산", 37.534, 126.902, 134000),
    ("영등포구", "문래동", "문래", 37.518, 126.895, 121000),
    ("강서구", "마곡동", "마곡", 37.560, 126.825, 126000),
    ("강서구", "화곡동", "화곡", 37.542, 126.840, 79000),
]
STEPS = ["intro", "visit", "nego", "contract", "done"]
ACTIONS = ["평면도와 관리비 내역 전달", "주말 재방문 시간 조율", "입주일과 금액 조정안 회신", "잔금 일정 확인", None]
NAMES = "지수 서윤 도현 정우 예린 민재 유진 가영 은호 수빈 태현 하윤 시우 연수 현진 민지 나연 승우 유나 지훈 준서 세영 지안 건우 동현 수연 은지 성민 주원 소영 현수 재원".split()


def rows():
    r = random.Random(219)
    names = [surname + name for surname in "김이박최정강윤장임한오서신권황안송전고문손양배조" for name in NAMES]
    r.shuffle(names)
    for district, dong, station, lat, lng, base in AREAS:
        for block, suffix in enumerate(["솔빛마루", "다온정원", "해온채", "늘봄테라스"]):
            walk = 4 + block * 3
            y = lat + (1 if block < 2 else -1) * walk * .00045
            x = lng + (-1 if block % 2 else 1) * walk * .0004
            for floor in r.sample(range(2, 26), 20):
                area, rooms, baths, factor = r.choice([
                    (39.82, 2, 1, .73), (49.96, 2, 1, .86), (59.94, 3, 2, 1),
                    (74.87, 3, 2, 1.17), (84.99, 3, 2, 1.31), (101.42, 4, 2, 1.49)])
                value = round(base * factor * (1.04 - block * .04 + floor * .003) / 500) * 500
                deposit = round(value * r.uniform(.44, .59) / 500) * 500
                kind = r.choice(["아파트 매수", "아파트 매수", "전세", "월세"])
                price = value if kind == "아파트 매수" else None
                jeonse = deposit if kind == "전세" else None
                bond = r.choice([5000, 10000, 15000]) if kind == "월세" else None
                # 월세 환산액을 5만원 단위로 반올림
                rent = round((deposit - bond) / 1200) * 5 if bond else None
                direction = r.choice(["남향", "남동향", "동향", "남서향"])
                feature = r.choice(["주방과 거실이 마주 보는 구조", "현관 수납장 확장", "거실 창호 교체", "안방 붙박이장 포함", "욕실 두 곳 수리" if baths == 2 else "욕실 수리"])
                note = r.choice(["오전 방문 시 채광 확인 권장", "도로 쪽 작은방 소음 확인 필요", "방문 하루 전 예약 필요", "지하 주차장 연결 동선 확인", "이사 날짜 2주 범위 협의 가능"])
                cx = dong + suffix
                listing = dict(title=f"[가상] {cx} {floor}층 {direction}", complex_name=cx,
                    address=f"서울 {district} {dong} {cx}", district=district,
                    price=price, jeonse_deposit=jeonse, monthly_deposit=bond, monthly_rent=rent,
                    area_m2=area, rooms=rooms, baths=baths, floor=f"{floor}/25층",
                    station=station+"역", station_walk_min=walk, park_walk_min=r.randint(3, 17),
                    lat=y+r.uniform(-.0004,.0004), lng=x+r.uniform(-.0005,.0005),
                    description=f"{direction}. {feature}. {note}. 가상 매물로 실제 위치와 무관합니다.", source=SOURCE)
                case = None
                if r.random() < .72:
                    customer = dict(name=names.pop()+" (가상)", district=district, deal_type=kind,
                        area_min=int(area)-r.choice([0, 3, 5]), station_walk_max=walk+r.randint(0,4),
                        budget_max=(price or jeonse or bond)+r.choice([0,500,1000,2000]),
                        monthly_rent_max=rent+10 if rent else None)
                    stage = r.choices(STEPS+["dropped"], [30,25,15,8,7,15])[0]
                    history = STEPS[:2]+[stage] if stage=="dropped" else STEPS[:STEPS.index(stage)+1]
                    memo = r.choice(["출퇴근 시간대 역까지 직접 걸어볼 예정", "주차 두 대 가능 여부 문의", "가구 배치용 실측 도면 요청", "입주 전 도배 가능 여부 문의"])
                    case = customer, history, memo
                yield listing, case, r.randint(18, 90)


def insert(conn, table, **data):
    # 테이블과 열 이름은 이 모듈 내부 상수만 사용한다.
    cols = ", ".join(data)
    params = ", ".join(["%s"] * len(data))
    return conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({params}) RETURNING id",
                        tuple(data.values())).fetchone()["id"]


def populate(conn, tenant, agents):
    now = datetime.now(timezone(timedelta(hours=9)))
    for i, (listing, case, days) in enumerate(rows()):
        start = now - timedelta(days=days)
        actor = dict(tenant_id=tenant, agent_id=agents[i % len(agents)])
        lid = insert(conn, "listings", **actor, **listing, label=f"H{i+1:04}",
                     source_date=start.date(), created_at=start)
        amount = listing["price"] or listing["jeonse_deposit"] or listing["monthly_deposit"]
        if listing["price"] and i % 3 == 0:
            insert(conn, "listing_price_history", listing_id=lid, price=amount+2000, changed_at=start.date())
            start += timedelta(days=4)
        insert(conn, "listing_price_history", listing_id=lid, price=amount, changed_at=start.date())
        if not case:
            continue
        customer, history, memo = case
        cid = insert(conn, "customers", **actor, **customer, created_at=start)
        insert(conn, "activities", customer_id=cid, user_id=actor["agent_id"], text=memo, at=start)
        stage = history[-1]
        dropped = stage == "dropped"
        did = insert(conn, "deals", **actor, listing_id=lid, customer_id=cid, stage=stage,
                     next_action=None if dropped else ACTIONS[STEPS.index(stage)],
                     dropped_reason="방문 후 입주 일정 불일치" if dropped else None,
                     created_at=start, stage_changed_at=start+timedelta(days=3*(len(history)-1)))
        for j, step in enumerate(history):
            insert(conn, "deal_events", deal_id=did, user_id=actor["agent_id"],
                   from_stage=history[j-1] if j else None, to_stage=step, at=start+timedelta(days=3*j))


def main():
    from . import db
    from .config import settings

    if settings.app_env != "development" or not settings.seed_on_start:
        raise SystemExit("개발 환경에서 기본 시드를 켠 경우만 실행할 수 있습니다.")
    db.open_pool()
    with db.tx() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(781266)")
        users = conn.execute("""SELECT u.id, u.tenant_id FROM users u JOIN tenants t ON t.id=u.tenant_id
            WHERE t.name='하늘공인중개사사무소' AND u.email IN
            ('agent@hanul.test','park@hanul.test','lee@hanul.test') ORDER BY u.id""").fetchall()
        if len(users) != 3 or len({u["tenant_id"] for u in users}) != 1:
            raise SystemExit("기본 시드 사무소와 담당자 3명을 확인하세요.")
        tenant = users[0]["tenant_id"]
        if conn.execute("SELECT 1 FROM listings WHERE tenant_id=%s AND source=%s", (tenant, SOURCE)).fetchone():
            print("이미 적재된 가상 사례가 있어 건너뜁니다.")
            return
        populate(conn, tenant, [u["id"] for u in users])
    print("가상 매물 960건과 상담 이력 적재 완료")


if __name__ == "__main__":
    main()
