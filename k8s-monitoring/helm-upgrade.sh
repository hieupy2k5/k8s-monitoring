#!/usr/bin/env bash
# Nang cap kube-prometheus-stack voi DAY DU cac file values (thieu file nao se mat cau hinh do).
set -euo pipefail
cd "$(dirname "$0")"
# Telegram chi bat khi da tao Secret (telegram/setup-telegram.sh)
EXTRA=()
if kubectl --context kind-monitoring -n monitoring get secret alertmanager-telegram >/dev/null 2>&1; then
  EXTRA=(-f monitoring/telegram-values.yaml)
fi
helm upgrade monitoring prometheus-community/kube-prometheus-stack \
  --kube-context kind-monitoring -n monitoring --version 92.17.1 \
  -f monitoring/values.yaml \
  -f monitoring/remote-write-values.yaml \
  -f monitoring/grafana-clickhouse-values.yaml \
  -f monitoring/alerting-values.yaml   "${EXTRA[@]}" \
  --wait --timeout 10m "$@"
