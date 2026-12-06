#!/usr/bin/env bash
# Chay SQL tu stdin trong clickhouse-0. Dung: bash experiments/chq.sh [FORMAT] < file.sql
kubectl --context kind-monitoring -n monitoring exec -i clickhouse-0 -- \
  sh -c 'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --multiquery --format "'"${1:-PrettyCompactMonoBlock}"'"'
