#!/usr/bin/env bash
# Tao bang/view phat hien bat thuong dai han, user ClickHouse chi doc anomaly cho Prometheus,
# Secret clickhouse-metrics-reader va ScrapeConfig. Chay lai an toan.
set -euo pipefail
cd "$(dirname "$0")"
K="kubectl --context kind-monitoring -n monitoring"
CH(){ $K exec -i clickhouse-0 -- sh -c 'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --multiquery'; }
CH < clickhouse-anomaly.sql
if ! $K get secret clickhouse-metrics-reader >/dev/null 2>&1; then
  $K create secret generic clickhouse-metrics-reader --from-literal=username=metrics_reader \
    --from-literal=password="$(head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 32)" >/dev/null
fi
PW=$($K get secret clickhouse-metrics-reader -o jsonpath='{.data.password}' | base64 -d)
printf "CREATE USER IF NOT EXISTS metrics_reader IDENTIFIED WITH sha256_password BY '%s';\nALTER USER metrics_reader IDENTIFIED WITH sha256_password BY '%s';\nGRANT SELECT ON observability.anomaly_prometheus TO metrics_reader;\nGRANT SELECT ON observability.anomaly_scores TO metrics_reader;\n" "$PW" "$PW" | CH
$K apply -f scrapeconfig-clickhouse-anomaly.yaml
echo "ok: anomaly tables, user metrics_reader (SELECT anomaly only), ScrapeConfig"
