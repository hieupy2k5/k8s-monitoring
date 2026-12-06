#!/usr/bin/env bash
# T3: do do tre truy van ClickHouse theo do dai khoang thoi gian, raw view vs unique view.
# Moi cau hinh chay N lan; ghi elapsed (giay, do clickhouse-client --time) vao CSV.
set -u; cd "$(dirname "$0")/.."
N=${N:-10}; TS=$(date -u +%Y%m%dT%H%M%SZ); OUT=results/t3/$TS; mkdir -p $OUT
K="kubectl --context kind-monitoring -n monitoring"
echo "view,range,query,run,elapsed_s,result_rows" > $OUT/latency.csv
q_dash(){ cat <<SQL
SELECT toStartOfInterval(timestamp, INTERVAL $3) t, concat(tags['pod'],' / ',tags['container']) s, avg(value)/1048576 v
FROM observability.$1 WHERE timestamp >= now() - INTERVAL $2 AND metric_name='container_memory_working_set_bytes'
AND tags['namespace']='monitoring' AND tags['container']!='' AND tags['container']!='POD' GROUP BY t,s
SQL
}
q_cpu(){ cat <<SQL
SELECT tags['pod'] p, (max(value)-min(value)) / greatest(dateDiff('second', min(timestamp), max(timestamp)),1) AS avg_cores
FROM observability.$1 WHERE timestamp >= now() - INTERVAL $2 AND metric_name='container_cpu_usage_seconds_total'
AND tags['namespace']='monitoring' AND tags['container']!='' AND tags['cpu']='total' GROUP BY p ORDER BY avg_cores DESC
SQL
}
q_rollup(){ cat <<SQL
SELECT toStartOfInterval(bucket, INTERVAL $3) t, concat(tags['pod'],' / ',tags['container']) s, avg(avg_value)/1048576 v
FROM observability.metric_rollup_5m_view WHERE bucket >= now() - INTERVAL $2 AND metric_name='container_memory_working_set_bytes'
AND tags['namespace']='monitoring' AND tags['container']!='' AND tags['container']!='POD' GROUP BY t,s
SQL
}
# Bang gop 5 phut: chi so sanh truy van dashboard o khoang dai (1 ngay, 7 ngay)
for spec in "1 DAY|15 MINUTE" "7 DAY|1 HOUR" "30 DAY|6 HOUR"; do
  R=${spec%|*}; STEP=${spec#*|}
  for i in $(seq 1 $N); do
    SQL=$(q_rollup x "$R" "$STEP")
    res=$(echo "$SQL FORMAT TSV" | $K exec -i clickhouse-0 -- sh -c 'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --time' 2>&1 >/tmp/t3rows)
    echo "metric_rollup_5m_view,$R,dash,$i,$(echo "$res" | tail -1),$(wc -l </tmp/t3rows)" >> $OUT/latency.csv
  done
done
for view in metric_samples metric_samples_unique; do
 for spec in "1 HOUR|1 MINUTE" "6 HOUR|5 MINUTE" "1 DAY|15 MINUTE" "7 DAY|1 HOUR" "30 DAY|6 HOUR"; do
  R=${spec%|*}; STEP=${spec#*|}
  for qn in dash cpu; do
   for i in $(seq 1 $N); do
     if [ $qn = dash ]; then SQL=$(q_dash $view "$R" "$STEP"); else SQL=$(q_cpu $view "$R"); fi
     res=$(echo "$SQL FORMAT TSV" | $K exec -i clickhouse-0 -- sh -c 'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --time' 2>&1 >/tmp/t3rows)
     rows=$(wc -l </tmp/t3rows)
     echo "$view,$R,$qn,$i,$(echo "$res" | tail -1),$rows" >> $OUT/latency.csv
   done
  done
 done
done
python3 - "$OUT" <<'PY'
import csv,sys,statistics as st,collections,json
rows=list(csv.DictReader(open(sys.argv[1]+"/latency.csv")))
g=collections.defaultdict(list); n=collections.defaultdict(set)
for r in rows: g[(r["view"],r["range"],r["query"])].append(float(r["elapsed_s"])); n[(r["view"],r["range"],r["query"])].add(r["result_rows"])
out=[]
for k,v in g.items():
    v2=sorted(v[1:]) # bo lan 1 (cold) khoi p50/p95
    p95=v2[min(len(v2)-1, round(0.95*(len(v2)-1)))]
    out.append(dict(view=k[0],range=k[1],query=k[2],cold_ms=round(v[0]*1000,1),p50_ms=round(st.median(v2)*1000,1),p95_ms=round(p95*1000,1),result_rows=sorted(n[k])))
json.dump(out,open(sys.argv[1]+"/summary.json","w"),indent=1)
for o in out: print(o)
PY
# kich thuoc du lieu tai thoi diem do
echo "SELECT count() rows, min(timestamp), max(timestamp) FROM observability.metric_samples FORMAT PrettyCompact" | $K exec -i clickhouse-0 -- sh -c 'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD"' | tee $OUT/dataset.txt
echo "Evidence: $OUT"
