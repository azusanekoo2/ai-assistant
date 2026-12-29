#!/usr/bin/env bash
# 仅创建本次测试的隔离容器和匿名卷。无端口映射、无外网、无业务库挂载。
set -euo pipefail
cd "$(dirname "$0")/.."
image="${1:-ai-assistant:local-verification}"
cid="$(docker run --pull=never --rm --detach --network none \
    --mount type=volume,dst=/app/data \
    -e LOCAL_SMOKE_TEST=1 -e EMBEDDING_BASE_URL=http://127.0.0.1:9193/v1 \
    -e EMBEDDING_MODEL=offline -e EMBEDDING_API_KEY=offline \
    -e DEEPSEEK_BASE_URL=http://127.0.0.1:9193/v1 -e DEEPSEEK_API_KEY=offline \
    -e DEEPSEEK_MODEL=offline \
    "$image")"
trap 'docker stop --time 10 "$cid" >/dev/null' EXIT
docker exec -i "$cid" python - init < tests/container/smoke.py
docker restart --time 10 "$cid" >/dev/null
docker exec -i "$cid" python - verify < tests/container/smoke.py
