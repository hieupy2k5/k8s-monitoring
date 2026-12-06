"""T1b - so sanh TOAN BO series cua 4 metric remote-write giua Prometheus va ClickHouse.

Chay trong Ubuntu WSL (kubectl context kind-monitoring), tu thu muc goc du an:
    python3 experiments/compare_all.py [END_EPOCH] [WINDOW_SECONDS] [OUT_DIR]

Doc truc tiep inner tables cua TimeSeries (tu phat hien UUID) de:
  - khong phu thuoc UUID hard-code,
  - dem duoc ca ban ghi trung (raw) lan ket qua sau khu trung (dedup trong Python),
  - tach rieng stale marker (NaN) ma Prometheus gui khi series bien mat.
"""
import csv, json, subprocess, sys, time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode

METRICS = ["up", "kube_node_info", "container_cpu_usage_seconds_total", "container_memory_working_set_bytes"]
EXTERNAL = {"prometheus", "prometheus_replica", "__name__"}  # nhan ngoai do operator gan khi remote write
API = "/api/v1/namespaces/monitoring/services/monitoring-kube-prometheus-prometheus:9090/proxy/api/v1/query?"


def kubectl(*args, stdin=None):
    return subprocess.run(["kubectl", "--context", "kind-monitoring", "-n", "monitoring", *args],
                          input=stdin, text=True, check=True, stdout=subprocess.PIPE).stdout


def ch(sql):
    return kubectl("exec", "-i", "clickhouse-0", "--", "sh", "-c",
                   'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD"', stdin=sql)


def dec(v):
    s = str(v).strip()
    if s.lower() in ("nan", "+nan", "-nan"):
        return None
    return Decimal(s)


end = int(sys.argv[1]) if len(sys.argv) > 1 else int(time.time()) - 180
window = int(sys.argv[2]) if len(sys.argv) > 2 else 1800
start = end - window
stamp = datetime.fromtimestamp(end, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
out = Path(sys.argv[3]) if len(sys.argv) > 3 else Path("results/t1b") / stamp
out.mkdir(parents=True, exist_ok=True)

# ---- nguon: Prometheus (raw samples trong (start, end]) ----
sel = '{__name__=~"%s"}[%ds]' % ("|".join(METRICS), window)
raw = kubectl("get", "--raw", API + urlencode({"query": sel, "time": end}))
(out / "prometheus.json").write_text(raw)
src = defaultdict(Counter)  # (metric, labels) -> Counter((ms, value))
for s in json.loads(raw)["data"]["result"]:
    m = s["metric"]
    key = (m["__name__"], tuple(sorted((k, v) for k, v in m.items() if k != "__name__")))
    for t, v in s["values"]:
        src[key][(int(Decimal(str(t)) * 1000), dec(v))] += 1

# ---- dich: ClickHouse inner tables ----
uuid = ch("SELECT uuid FROM system.tables WHERE database='observability' AND name='prometheus_metrics'").strip()
samples_t = f"observability.`.inner_id.samples.{uuid}`"
tags_t = f"observability.`.inner_id.tags.{uuid}`"
tag_rows = ch(f"SELECT DISTINCT concat(toString(id.1),'_',toString(id.2)) AS id, metric_name, tags FROM {tags_t} "
              f"WHERE metric_name IN ({','.join(repr(m) for m in METRICS)}) FORMAT JSONEachRow")
id2key, ext_seen = {}, Counter()
for line in tag_rows.splitlines():
    r = json.loads(line)
    for k in r["tags"]:
        if k in EXTERNAL:
            ext_seen[k] += 1
    labels = tuple(sorted((k, v) for k, v in r["tags"].items() if k not in EXTERNAL and v != ""))
    id2key[r["id"]] = (r["metric_name"], labels)
rows = ch(f"SELECT concat(toString(id.1),'_',toString(id.2)), toUnixTimestamp64Milli(timestamp), value FROM {samples_t} "
          f"WHERE timestamp > fromUnixTimestamp64Milli({start*1000}) AND timestamp <= fromUnixTimestamp64Milli({end*1000}) "
          f"FORMAT TSV")
dst_raw = defaultdict(Counter)
stale = Counter()
unknown_ids = 0
for line in rows.splitlines():
    i, ms, v = line.split("\t")
    key = id2key.get(i)
    if key is None:
        unknown_ids += 1
        continue
    val = dec(v)
    if val is None:
        stale[key[0]] += 1
        continue
    dst_raw[key][(int(ms), val)] += 1

# Prometheus tra ve nhan khong co label rong; dong bo dinh dang key
src = {(m, tuple((k, v) for k, v in l if v != "")): c for (m, l), c in src.items()}

per_metric = {m: Counter() for m in METRICS}
series_rows, missing_list = [], []
for key in sorted(set(src) | set(dst_raw)):
    m = key[0]
    s, d_raw = src.get(key, Counter()), dst_raw.get(key, Counter())
    d = Counter({k: 1 for k in d_raw})  # khu trung (timestamp, value)
    s_ts = {t for t, _ in s}
    d_ts = {t for t, _ in d}
    stats = dict(source=sum(s.values()), dest_raw=sum(d_raw.values()), dest_unique=len(d),
                 matched=sum((s & d).values()), missing=len(s_ts - d_ts), extra=len(d_ts - s_ts),
                 value_mismatch=len({t for t, v in d if t in s_ts and (t, v) not in s}),
                 raw_duplicates=sum(n - 1 for n in d_raw.values()))
    stats["series_only_in_source"] = int(not d and bool(s))
    stats["series_only_in_dest"] = int(not s and bool(d))
    per_metric[m].update(stats)
    per_metric[m]["series"] += 1
    series_rows.append([m, json.dumps(dict(key[1]), ensure_ascii=False), *stats.values()])
    for t in sorted(s_ts - d_ts):
        missing_list.append([m, json.dumps(dict(key[1]), ensure_ascii=False), t,
                             datetime.fromtimestamp(t / 1000, timezone.utc).isoformat()])

totals = Counter()
for m in METRICS:
    totals.update(per_metric[m])
def pct(a, b):
    return round(100.0 * a / b, 4) if b else None
summary = dict(
    window_utc=[datetime.fromtimestamp(start, timezone.utc).isoformat(), datetime.fromtimestamp(end, timezone.utc).isoformat()],
    start_exclusive_epoch=start, end_inclusive_epoch=end, timeseries_uuid=uuid,
    external_labels_seen_in_clickhouse=dict(ext_seen), stale_markers_nan=dict(stale), rows_with_unknown_id=unknown_ids,
    per_metric={m: dict(per_metric[m]) for m in METRICS}, totals=dict(totals),
    completeness_pct=pct(totals["matched"], totals["source"]),
    raw_duplicate_pct=pct(totals["raw_duplicates"], totals["dest_raw"]),
    passed=totals["source"] > 0 and totals["missing"] == 0 and totals["extra"] == 0 and totals["value_mismatch"] == 0,
)
(out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
with (out / "per_series.csv").open("w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["metric", "labels", "source", "dest_raw", "dest_unique", "matched", "missing", "extra",
                "value_mismatch", "raw_duplicates", "series_only_in_source", "series_only_in_dest"])
    w.writerows(series_rows)
with (out / "missing.csv").open("w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["metric", "labels", "timestamp_ms", "timestamp_utc"])
    w.writerows(missing_list)
print(json.dumps({k: summary[k] for k in ("window_utc", "totals", "completeness_pct", "raw_duplicate_pct", "stale_markers_nan", "passed")}, indent=2))
print("Evidence:", out.resolve())
