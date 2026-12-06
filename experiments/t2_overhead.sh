#!/usr/bin/env bash
# T2 (quan sat, khong phai A/B): chi phi cua nhanh remote write -> ClickHouse tren 1 gio du lieu day du.
set -u; cd "$(dirname "$0")/.."
AT=${AT:-1794481200}  # 2026-11-12T11:00Z, cua so [10:00,11:00]
OUT=results/t2/$(date -u -d @$AT +%Y%m%dT%H%MZ); mkdir -p $OUT
K="kubectl --context kind-monitoring -n monitoring"
pq(){ $K get --raw "/api/v1/namespaces/monitoring/services/monitoring-kube-prometheus-prometheus:9090/proxy/api/v1/query?$(python3 -c 'import sys,urllib.parse;print(urllib.parse.urlencode({"query":sys.argv[1],"time":sys.argv[2]}))' "$1" "$AT")"; }
while IFS='|' read -r name q; do
  r=$(pq "$q"); echo "{\"name\":\"$name\",\"response\":$r}" >> $OUT/raw.jsonl
  printf "%-42s " "$name"; echo "$r" | python3 -c 'import sys,json
for s in json.load(sys.stdin)["data"]["result"]: print(round(float(s["value"][1]),4), {k:v for k,v in s["metric"].items() if k in ("container",)} or "", end="  ")
print()'
done <<'Q'
prom_samples_appended_per_s|rate(prometheus_tsdb_head_samples_appended_total[1h])
rw_samples_sent_per_s|rate(prometheus_remote_storage_samples_total{remote_name="clickhouse"}[1h])
rw_bytes_sent_per_s|rate(prometheus_remote_storage_bytes_total{remote_name="clickhouse"}[1h])
rw_fraction_of_ingest_pct|100*sum(rate(prometheus_remote_storage_samples_total{remote_name="clickhouse"}[1h]))/sum(rate(prometheus_tsdb_head_samples_appended_total[1h]))
rw_failed_per_s|rate(prometheus_remote_storage_samples_failed_total{remote_name="clickhouse"}[1h])
rw_max_lag_s|max_over_time((prometheus_remote_storage_queue_highest_timestamp_seconds{remote_name="clickhouse"} - ignoring(remote_name,url) group_right prometheus_remote_storage_queue_highest_sent_timestamp_seconds{remote_name="clickhouse"})[1h:30s])
rw_avg_lag_s|avg_over_time((prometheus_remote_storage_queue_highest_timestamp_seconds{remote_name="clickhouse"} - ignoring(remote_name,url) group_right prometheus_remote_storage_queue_highest_sent_timestamp_seconds{remote_name="clickhouse"})[1h:30s])
rw_send_latency_p99_s|histogram_quantile(0.99, sum by (le) (rate(prometheus_remote_storage_sent_batch_duration_seconds_bucket{remote_name="clickhouse"}[1h])))
cpu_cores_avg|sum by (container) (rate(container_cpu_usage_seconds_total{namespace="monitoring",container=~"prometheus|clickhouse|grafana|alertmanager"}[1h]))
mem_MiB_avg|sum by (container) (avg_over_time(container_memory_working_set_bytes{namespace="monitoring",container=~"prometheus|clickhouse|grafana"}[1h]))/1048576
mem_MiB_max|sum by (container) (max_over_time(container_memory_working_set_bytes{namespace="monitoring",container=~"prometheus|clickhouse|grafana"}[1h]))/1048576
prom_tsdb_blocks_MiB|prometheus_tsdb_storage_blocks_bytes/1048576
prom_head_series|prometheus_tsdb_head_series
rule_eval_s_avg|sum by (rule_group) (avg_over_time(prometheus_rule_group_last_duration_seconds{rule_group=~".*lab.*"}[1h]))
ch_anomaly_scrape_s_avg|avg_over_time(scrape_duration_seconds{job="clickhouse-anomaly"}[1h])
alertmanager_cpu_cores_avg|sum(rate(container_cpu_usage_seconds_total{namespace="monitoring",container="alertmanager"}[1h]))
alertmanager_mem_MiB_avg|sum(avg_over_time(container_memory_working_set_bytes{namespace="monitoring",container="alertmanager"}[1h]))/1048576
Q
echo "--- ClickHouse: thoi gian tinh lai bang diem bat thuong (refreshable MV)"
echo "SELECT view, status, last_success_duration_ms FROM system.view_refreshes WHERE database='observability' FORMAT PrettyCompact" | bash experiments/chq.sh 2>/dev/null | tee $OUT/anomaly-refresh.txt || true
echo "SELECT event_time, query_duration_ms, read_rows, formatReadableSize(memory_usage) mem FROM system.query_log WHERE type='QueryFinish' AND query LIKE '%anomaly_scores_now%' AND query NOT LIKE '%query_log%' AND event_time > now() - INTERVAL 1 HOUR ORDER BY event_time DESC LIMIT 12 FORMAT PrettyCompact" | bash experiments/chq.sh | tee $OUT/anomaly-query-cost.txt

echo "--- ClickHouse: dung luong theo ngay (samples table)"
echo "SELECT toDate(timestamp) d, count() rows, uniqExact(id) series FROM observability.\`.inner_id.samples.0da4deb3-57f6-4edb-8852-e02078572ea9\` GROUP BY d ORDER BY d FORMAT PrettyCompact" | bash experiments/chq.sh | tee $OUT/clickhouse-per-day.txt
echo "Evidence: $OUT"
