#!/usr/bin/env bash
# Tao user ClickHouse chi duoc ghi vao bang alert_notifications_raw/alert_events (cho Alertmanager webhook;
# materialized view chay voi quyen cua nguoi ghi nen can them SELECT(payload))
# va Secret k8s "clickhouse-alert-writer" chua mat khau. Mat khau sinh ngau nhien, khong in ra.
# Chay lai an toan (idempotent): neu Secret da co thi dung lai mat khau cu.
set -euo pipefail
K="kubectl --context kind-monitoring -n monitoring"
if ! $K get secret clickhouse-alert-writer >/dev/null 2>&1; then
  $K create secret generic clickhouse-alert-writer \
    --from-literal=username=alert_writer \
    --from-literal=password="$(head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 32)" >/dev/null
  echo "created secret clickhouse-alert-writer"
fi
PW=$($K get secret clickhouse-alert-writer -o jsonpath='{.data.password}' | base64 -d)
printf "CREATE USER IF NOT EXISTS alert_writer IDENTIFIED WITH sha256_password BY '%s';\nALTER USER alert_writer IDENTIFIED WITH sha256_password BY '%s';\nGRANT INSERT, SELECT(payload) ON observability.alert_notifications_raw TO alert_writer;\nGRANT INSERT ON observability.alert_events TO alert_writer;\n" "$PW" "$PW" |
  $K exec -i clickhouse-0 -- sh -c 'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --multiquery'
echo "user alert_writer: chi INSERT vao alert_notifications_raw/alert_events (+SELECT payload cho materialized view)"
