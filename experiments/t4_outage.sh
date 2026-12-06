#!/usr/bin/env bash
# T4b: gian doan ClickHouse co kiem soat. Scale StatefulSet 0 trong OUTAGE giay (PVC giu nguyen),
# bat lai, cho remote write gui bu, roi so sanh day du du lieu tren cua so bao trum su co.
set -u; cd "$(dirname "$0")/.."
OUTAGE=${OUTAGE:-300}; TS=$(date -u +%Y%m%dT%H%M%SZ); OUT=results/t4/$TS; mkdir -p $OUT
exec > >(tee "$OUT/run.log") 2>&1
K="kubectl --context kind-monitoring -n monitoring"
pq(){ $K get --raw "/api/v1/namespaces/monitoring/services/monitoring-kube-prometheus-prometheus:9090/proxy/api/v1/query?$(python3 -c 'import sys,urllib.parse;print(urllib.parse.urlencode({"query":sys.argv[1]}))' "$1")" | python3 -c 'import sys,json;r=json.load(sys.stdin)["data"]["result"];print(r[0]["value"][1] if r else "none")'; }
snap(){ echo "[$(date -u +%T)] $1 | sent=$(pq 'prometheus_remote_storage_samples_total{remote_name="clickhouse"}') failed=$(pq 'prometheus_remote_storage_samples_failed_total{remote_name="clickhouse"}') retried=$(pq 'prometheus_remote_storage_samples_retried_total{remote_name="clickhouse"}') pending=$(pq 'prometheus_remote_storage_samples_pending{remote_name="clickhouse"}') lag_s=$(pq 'prometheus_remote_storage_queue_highest_timestamp_seconds{remote_name="clickhouse"} - ignoring(remote_name,url) group_right prometheus_remote_storage_queue_highest_sent_timestamp_seconds{remote_name="clickhouse"}')"; }
T0=$(date +%s); snap "baseline"
$K scale statefulset clickhouse --replicas=0; $K wait --for=delete pod/clickhouse-0 --timeout=120s
T_DOWN=$(date +%s); echo "ClickHouse DOWN at $(date -u -d @$T_DOWN +%T)Z"
for i in $(seq 60 60 $OUTAGE); do sleep 60; snap "outage +${i}s"; done
$K scale statefulset clickhouse --replicas=1; sleep 5; $K wait --for=condition=Ready pod/clickhouse-0 --timeout=300s
T_UP=$(date +%s); echo "ClickHouse UP at $(date -u -d @$T_UP +%T)Z (downtime $((T_UP-T_DOWN))s)"
for i in 30 60 90 120 180 240; do sleep 30; [ $i -le 120 ] || sleep 30; snap "recovery"; done
END=$(( $(date +%s) - 60 )); START=$(( T_DOWN - 300 ))
echo "{\"t_down\":$T_DOWN,\"t_up\":$T_UP,\"window_start\":$START,\"window_end\":$END}" > $OUT/timeline.json
python3 experiments/compare_all.py $END $((END-START)) $OUT/compare | sed -n '/window_utc/,/passed/p'
