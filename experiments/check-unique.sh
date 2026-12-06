#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")/.."
kubectl --context kind-monitoring -n monitoring exec -i clickhouse-0 -- sh -c \
  'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --multiquery' \
  < experiments/create-unique-samples.sql
cp experiments/create-unique-samples.sql ~/projects/k8s-monitoring/clickhouse/
python3 experiments/compare_memory.py 1793785800 --unique
python3 experiments/compare_memory.py 1793786400 --unique
