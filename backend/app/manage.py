"""운영 관리 명령. 시드와 회원가입을 끈 운영 DB에서 첫 사무소와 관리자 계정을 만든다.

    docker compose exec app python -m app.manage create-office --office "하늘공인중개사사무소" \
        --name "홍길동" --email admin@example.com

비밀번호는 명령줄 인자로 받지 않는다(셸 기록·프로세스 목록에 남지 않게). 터미널에서 두 번 입력하거나,
자동화할 때는 표준 입력으로 한 줄을 넘긴다: printf '%s\n' "$PW" | python -m app.manage create-office ... --password-stdin
시연용 샘플(매물·고객·거래·사무소 자료)은 기존 사무소에 넣는다: python -m app.manage seed-demo --email admin@example.com
처음 만든 사무소는 tenant id 1이 되어 PLATFORM_TENANT_ID 기본값과 맞는다(공개 자료 업로드 권한).
"""
from __future__ import annotations

import argparse
import getpass
import re
import sys

from . import db
from .security import hash_password

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def create_office(office: str, name: str, email: str, password: str) -> dict:
    office, name, email = office.strip(), name.strip(), email.strip().lower()
    if len(office) < 2 or not name or not _EMAIL.match(email):
        raise ValueError("사무소 이름(2자 이상), 관리자 이름, 올바른 이메일이 필요합니다.")
    if len(password) < 8:
        raise ValueError("비밀번호는 8자 이상이어야 합니다.")
    with db.tx() as conn:
        if conn.execute("SELECT 1 FROM users WHERE email = %s", (email,)).fetchone():
            raise ValueError("이미 있는 이메일입니다.")
        tenant = conn.execute("INSERT INTO tenants (name) VALUES (%s) RETURNING id, name", (office,)).fetchone()
        user = conn.execute(
            """INSERT INTO users (tenant_id, email, name, role, password_hash)
               VALUES (%s, %s, %s, 'admin', %s) RETURNING id, email""",
            (tenant["id"], email, name, hash_password(password)),
        ).fetchone()
    return {"tenant_id": tenant["id"], "office": tenant["name"], "user_id": user["id"], "email": user["email"]}


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass("관리자 비밀번호 (8자 이상): ")
    if first != getpass.getpass("한 번 더: "):
        raise ValueError("두 비밀번호가 다릅니다.")
    return first


def _bootstrap(config: str, only: str | None) -> int:
    from . import bootstrap

    try:
        plan = bootstrap.load_plan(config)
    except (OSError, ValueError) as e:
        print(f"실패: 설정 파일을 읽지 못했습니다 - {e}", file=sys.stderr)
        return 1
    db.open_pool()
    db.init_schema()
    failed = 0
    if only in (None, "documents"):
        print(f"공용 문서 {len(plan.documents)}건 (허용 라이선스: {', '.join(sorted(plan.allowed_licenses))})")
        s = bootstrap.run_documents(plan, print)
        print(f"→ 신규 {s['created']}, 이미 있음 {s['existing']}, 라이선스로 건너뜀 {s['skipped']}, 실패 {s['failed']}")
        failed += s["failed"]
    if only in (None, "public-data"):
        print("공공데이터 수집")
        s = bootstrap.run_public_data(plan, print)
        print(f"→ 성공 {s['ok']}, 실패 {s['failed']} (실패한 항목은 다시 실행하면 이어서 받습니다)")
        failed += s["failed"]
    return 1 if failed else 0


def _seed_demo(email: str) -> int:
    from .seed import seed_demo

    db.open_pool()
    db.init_schema()
    try:
        r = seed_demo(email)
    except ValueError as e:
        print(f"실패: {e}", file=sys.stderr)
        return 1
    if not r["created"]:
        print(f"{r['office']} (tenant {r['tenant_id']})에는 이미 시연 샘플이 있어 넣지 않았습니다.")
    else:
        print(f"{r['office']} (tenant {r['tenant_id']})에 시연 샘플을 넣었습니다: 매물 {r['listings']}"
              f"(서울 전역 {r['seoul_listings']}건 추가), 고객 {r['customers']}, 거래 {r['deals']}(서울 전역 {r.get('seoul_deals', 0)}건 추가), 사무소 자료 {r['documents']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.manage")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-office", help="사무소와 그 관리자 계정을 만든다")
    c.add_argument("--office", required=True)
    c.add_argument("--name", required=True)
    c.add_argument("--email", required=True)
    c.add_argument("--password-stdin", action="store_true", help="비밀번호를 표준 입력 한 줄로 받는다")
    b = sub.add_parser("bootstrap-public", help="공용 문서와 공공데이터를 설정 파일대로 적재한다 (다시 실행해도 중복 없음)")
    b.add_argument("--config", default="data/bootstrap/public.json")
    b.add_argument("--only", choices=["documents", "public-data"], help="한쪽만 적재한다")
    d = sub.add_parser("seed-demo", help="기존 사무소에 시연용 샘플 매물·고객·거래·사무소 자료를 넣는다 (공용 자료에는 넣지 않음)")
    d.add_argument("--email", required=True, help="샘플을 넣을 사무소의 관리자 이메일 (샘플 담당자가 된다)")
    args = p.parse_args(argv)
    if args.cmd == "bootstrap-public":
        return _bootstrap(args.config, args.only)
    if args.cmd == "seed-demo":
        return _seed_demo(args.email)
    try:
        password = _read_password(args.password_stdin)
        db.open_pool()
        db.init_schema()
        r = create_office(args.office, args.name, args.email, password)
    except ValueError as e:
        print(f"실패: {e}", file=sys.stderr)
        return 1
    print(f"만들었습니다: {r['office']} (tenant {r['tenant_id']}), 관리자 {r['email']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
