#!/usr/bin/env bash
# Kiem tra toan bo lab + T1b + bang chung retention/storage. Chay trong Ubuntu WSL:
#   cd <thu muc goc cua repo> && bash experiments/run_all.sh
set -u
cd "$(dirname "$0")/.."
TS=$(date -u +%Y%m%dT%H%M%SZ)
RUN="results/run/$TS"; mkdir -p "$RUN"
exec > >(tee "$RUN/run.log") 2>&1
K="kubectl --context kind-monitoring -n monitoring"
sec(){ echo; echo "################ $* ################"; }
chq(){ $K exec -i clickhouse-0 -- sh -c 'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --format PrettyCompactMonoBlock' ; }
promq_at(){ $K get --raw "/api/v1/namespaces/monitoring/services/monitoring-kube-prometheus-prometheus:9090/proxy/api/v1/query?$(python3 -c 'import sys,urllib.parse;print(urllib.parse.urlencode({"query":sys.argv[1],"time":sys.argv[2]}))' "$1" "$2")"; }
promq(){ $K get --raw "/api/v1/namespaces/monitoring/services/monitoring-kube-prometheus-prometheus:9090/proxy/api/v1/query?$(python3 -c 'import sys,urllib.parse;print(urllib.parse.urlencode({"query":sys.argv[1]}))' "$1")"; }
echo "RUN=$RUN  local=$(date '+%F %T %Z')  utc=$TS"

sec "0. Docker / kind containers"
docker version --format 'docker client {{.Client.Version}} / server {{.Server.Version}}' || { echo "!! Docker Engine chua chay"; exit 1; }
docker ps -a --filter name=monitoring- --format '{{.Names}} {{.Status}}'
for c in monitoring-control-plane monitoring-worker; do
  docker ps --filter name=$c --filter status=running -q | grep -q . || { echo "start $c"; docker start $c; }
done
kubectl --context kind-monitoring wait --for=condition=Ready nodes --all --timeout=240s
$K wait --for=condition=Ready pods --all --timeout=420s || echo "!! co pod chua Ready"

sec "1. Trang thai cluster"
kubectl config current-context
kind version; helm version --short; kubectl version 2>/dev/null | head -2
kubectl --context kind-monitoring get nodes -o wide
$K get pods -o wide
$K get pvc
$K get svc
helm list -n monitoring --kube-context kind-monitoring
echo "--- remoteWrite spec"
$K get prometheus monitoring-kube-prometheus-prometheus -o jsonpath='{.spec.remoteWrite[0].url}{"\n"}{.spec.remoteWrite[0].writeRelabelConfigs}{"\n"}{.spec.retention} {.spec.retentionSize}{"\n"}'
$K get prometheus monitoring-kube-prometheus-prometheus -o yaml > "$RUN/prometheus-cr.yaml"
helm get values monitoring -n monitoring --kube-context kind-monitoring > "$RUN/helm-values-effective.yaml"
sed -i -E 's/(password|adminPassword)(:\s*).*/\1\2<redacted>/I' "$RUN/helm-values-effective.yaml"

sec "2. ClickHouse: phien ban, bang, do tuoi du lieu"
UUID=$(echo "SELECT uuid FROM system.tables WHERE database='observability' AND name='prometheus_metrics' FORMAT TSV" | $K exec -i clickhouse-0 -- sh -c 'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD"')
echo "TimeSeries UUID = $UUID   (view metric_samples hard-code 0da4deb3-57f6-4edb-8852-e02078572ea9)"
chq <<SQL
SELECT version(), uptime() AS uptime_s, now() AS now_utc;
SELECT name, engine FROM system.tables WHERE database='observability' ORDER BY name;
SELECT t.metric_name, count() AS samples, count(DISTINCT s.id) AS series, min(s.timestamp) AS first_sample, max(s.timestamp) AS latest_sample,
       dateDiff('second', max(s.timestamp), now64(3)) AS lag_s
FROM observability.\`.inner_id.samples.$UUID\` s
INNER JOIN (SELECT DISTINCT id, metric_name FROM observability.\`.inner_id.tags.$UUID\`) t ON s.id = t.id
GROUP BY t.metric_name ORDER BY t.metric_name;
SQL

sec "3. Storage ClickHouse (system.parts)"
chq <<SQL
SELECT table, sum(rows) AS total_rows, sum(bytes_on_disk) AS disk_bytes, formatReadableSize(sum(bytes_on_disk)) AS on_disk,
       formatReadableSize(sum(data_uncompressed_bytes)) AS uncompressed,
       round(sum(data_uncompressed_bytes)/greatest(sum(data_compressed_bytes),1),2) AS ratio,
       round(sum(bytes_on_disk)/greatest(sum(rows),1),2) AS bytes_per_row_on_disk
FROM system.parts WHERE database='observability' AND active GROUP BY table ORDER BY table;
SELECT name, type, compression_codec, formatReadableSize(data_compressed_bytes) c, formatReadableSize(data_uncompressed_bytes) u
FROM system.columns WHERE database='observability' AND table='.inner_id.samples.$UUID';
SQL
chq <<SQL > "$RUN/clickhouse-schema.txt"
SHOW CREATE TABLE observability.prometheus_metrics;
SHOW CREATE TABLE observability.\`.inner_id.samples.$UUID\`;
SHOW CREATE TABLE observability.metric_samples;
SHOW CREATE TABLE observability.metric_samples_unique;
SQL

sec "4. Remote write health (Prometheus self-metrics)"
for q in \
 'prometheus_remote_storage_samples_total' \
 'prometheus_remote_storage_samples_failed_total' \
 'prometheus_remote_storage_samples_retried_total' \
 'prometheus_remote_storage_samples_dropped_total' \
 'prometheus_remote_storage_samples_pending' \
 'prometheus_remote_storage_shards' \
 'prometheus_remote_storage_queue_highest_timestamp_seconds - prometheus_remote_storage_queue_highest_sent_timestamp_seconds' \
 'prometheus_remote_storage_highest_timestamp_in_seconds' \
 'prometheus_remote_storage_queue_highest_sent_timestamp_seconds' \
 'rate(prometheus_remote_storage_samples_total[5m])' \
 'prometheus_tsdb_head_series' \
 'rate(prometheus_tsdb_head_samples_appended_total[5m])' \
 'prometheus_tsdb_lowest_timestamp_seconds' \
 'prometheus_tsdb_storage_blocks_bytes' \
 'sum by (pod,container) (container_memory_working_set_bytes{namespace="monitoring",container=~"prometheus|clickhouse|grafana"})' \
 'sum by (pod,container) (rate(container_cpu_usage_seconds_total{namespace="monitoring",container=~"prometheus|clickhouse|grafana"}[5m]))' \
 'count(up==1)' 'count(up)' ; do
  r=$(promq "$q" 2>&1)
  echo "$q"; echo "$r" | python3 -c 'import sys,json
try:
  d=json.load(sys.stdin)["data"]["result"]
  for s in d: print("   ",{k:v for k,v in s["metric"].items() if k in("pod","container","remote_name","job","instance")} or "", s["value"][1])
  print("    (empty)") if not d else None
except Exception as e: print("    ERR",e)'
  echo "{\"query\":$(printf '%s' "$q" | python3 -c 'import json,sys;print(json.dumps(sys.stdin.read()))'),\"response\":$r}" >> "$RUN/prometheus-selfmetrics.jsonl"
done

sec "5. Bang chung retention: cua so 04/11 09:40-10:00 UTC"
SEL='container_memory_working_set_bytes{namespace="monitoring",pod="prometheus-monitoring-kube-prometheus-prometheus-0",container="prometheus"}'
echo "Prometheus count_over_time tai 2026-11-04T10:00Z:"; promq_at "count_over_time(${SEL}[20m])" 1793786400 | tee "$RUN/retention-prometheus.json"; echo
echo "Oldest sample in Prometheus TSDB:"; promq 'prometheus_tsdb_lowest_timestamp_seconds' ; echo
chq <<SQL | tee "$RUN/retention-clickhouse.txt"
SELECT count() AS clickhouse_rows_raw, uniqExact(s.timestamp) AS distinct_ts, min(s.timestamp), max(s.timestamp)
FROM observability.\`.inner_id.samples.$UUID\` s
WHERE s.id IN (SELECT id FROM observability.\`.inner_id.tags.$UUID\` WHERE metric_name='container_memory_working_set_bytes'
               AND tags['namespace']='monitoring' AND tags['pod']='prometheus-monitoring-kube-prometheus-prometheus-0' AND tags['container']='prometheus')
  AND s.timestamp > toDateTime64('2026-11-04 09:40:00',3,'UTC') AND s.timestamp <= toDateTime64('2026-11-04 10:00:00',3,'UTC');
SQL

sec "6. Query dashboard: raw view vs unique view (1h gan nhat, 3 lan)"
for v in metric_samples metric_samples_unique; do for i in 1 2 3; do
  echo "SELECT toStartOfMinute(timestamp) t, concat(tags['pod'],' / ',tags['container']) s, avg(value)/1048576 FROM observability.$v
WHERE timestamp >= now() - INTERVAL 1 HOUR AND metric_name='container_memory_working_set_bytes' AND tags['namespace']='monitoring'
AND tags['container']!='' AND tags['container']!='POD' GROUP BY t,s FORMAT Null" | \
  timeout 180 $K exec -i clickhouse-0 -- sh -c 'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --time' 2>&1 | sed "s/^/$v run$i elapsed_s=/"
done; done

sec "7. Grafana dashboard"
GF_USER=$($K get secret monitoring-grafana -o jsonpath='{.data.admin-user}' | base64 -d)
GF_PASS=$($K get secret monitoring-grafana -o jsonpath='{.data.admin-password}' | base64 -d)
$K port-forward svc/monitoring-grafana 13000:80 >/dev/null 2>&1 & PF=$!; sleep 6
GF_URL=http://127.0.0.1:13000 GF_USER="$GF_USER" GF_PASS="$GF_PASS" python3 experiments/grafana_dashboard.py "$RUN/grafana" --apply || echo "!! Grafana API loi (co the mat khau admin da doi tren UI)"
kill $PF 2>/dev/null; unset GF_PASS

sec "8. T1b: toan bo series 4 metric, cua so 60 phut"
python3 experiments/compare_all.py "$(( $(date +%s) - 180 ))" 3600 "$RUN/t1b-60m"

sec "9. T1 goc (1 series memory, 10 phut, view unique) de doi chieu lich su"
timeout 300 python3 experiments/compare_memory.py "$(( $(date +%s) - 180 ))" --unique || echo "!! compare_memory loi/timeout"

sec "XONG"; echo "Artifacts: $(pwd)/$RUN"
