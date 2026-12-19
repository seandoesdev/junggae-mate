#!/bin/sh
# 공용 문서·공공데이터 주기 적재. 서버 crontab에서 부른다 (README '운영 데이터 초기 적재' 참고)
#   15 4 * * * /opt/junggae-mate/deploy/cron/refresh-public.sh >> /var/log/junggae-mate-refresh.log 2>&1
# 같은 문서는 해시로 걸러지고 공공데이터는 갱신만 되므로 매일 돌려도 쌓이지 않는다. 결과는 관리자 화면 작업 목록에도 남는다.
set -eu
cd "$(dirname "$0")/../.."
echo "== $(date '+%F %T') bootstrap-public"
docker compose exec -T app python -m app.manage bootstrap-public
