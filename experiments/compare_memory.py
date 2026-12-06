"""Run with Python 3 in Ubuntu WSL, with kubectl configured for the lab."""
import csv
import json
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode


def kubectl(*args, stdin=None):
    return subprocess.run(
        ["kubectl", "--context", "kind-monitoring", "-n", "monitoring", *args],
        input=stdin, text=True, check=True, stdout=subprocess.PIPE,
    ).stdout


metric = "container_memory_working_set_bytes"
pod = "prometheus-monitoring-kube-prometheus-prometheus-0"
selector = f'{metric}{{namespace="monitoring",pod="{pod}",container="prometheus"}}'
end = int(sys.argv[1]) if len(sys.argv) > 1 else int(time.time()) - 120
start = end - 600
out = Path("results/t1") / datetime.fromtimestamp(end, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
dedup = sys.argv[2:] == ["--unique"]
view = "metric_samples_unique" if dedup else "metric_samples"
if dedup:
    out = out / "unique"
out.mkdir(parents=True, exist_ok=True)
params = urlencode({"query": selector + "[10m]", "time": end})
api = "/api/v1/namespaces/monitoring/services/monitoring-kube-prometheus-prometheus:9090/proxy/api/v1/query?"
raw = kubectl("get", "--raw", api + params)
(out / "prometheus.json").write_text(raw)
series = json.loads(raw)["data"]["result"]
if len(series) != 1:
    sys.exit(f"Expected one source series, found {len(series)}. Inspect {out}/prometheus.json")

labels = series[0]["metric"]
source = [(int(Decimal(str(t)) * 1000), Decimal(v)) for t, v in series[0]["values"]]
sql = f"""
SELECT toUnixTimestamp64Milli(timestamp) AS ms, value, tags
FROM observability.{view}
WHERE metric_name = '{metric}' AND tags['namespace'] = 'monitoring'
  AND tags['pod'] = '{pod}' AND tags['container'] = 'prometheus'
  AND timestamp > fromUnixTimestamp64Milli({start * 1000})
  AND timestamp <= fromUnixTimestamp64Milli({end * 1000})
ORDER BY timestamp FORMAT JSONEachRow
"""
raw = kubectl("exec", "-i", "clickhouse-0", "--", "sh", "-c",
              'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD"',
              stdin=sql)
(out / "clickhouse.jsonl").write_text(raw)
dest = []
for line in raw.splitlines():
    row = json.loads(line, parse_float=Decimal)
    if all(row["tags"].get(k) == v for k, v in labels.items() if k != "__name__"):
        dest.append((int(row["ms"]), Decimal(str(row["value"]))))

src, dst = Counter(source), Counter(dest)
src_times = Counter(t for t, _ in source)
dst_times = Counter(t for t, _ in dest)
matched = sum((src & dst).values())
missing = len(src_times.keys() - dst_times.keys())
extra = len(dst_times.keys() - src_times.keys())
duplicates = sum(n - 1 for n in dst_times.values())
wrong = sum(n for (t, v), n in (dst - src).items() if t in src_times and (t, v) not in src)
summary = dict(metric=metric, labels=labels, start_exclusive_epoch=start, end_inclusive_epoch=end,
               source_samples=len(source), destination_samples=len(dest), matched=matched,
               missing_timestamps=missing, extra_timestamps=extra, duplicate_destination_rows=duplicates,
               wrong_value_rows=wrong, passed=bool(source) and src == dst and duplicates == 0)
(out / "summary.json").write_text(json.dumps(summary, indent=2))
with (out / "comparison.csv").open("w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["timestamp_ms", "value_bytes", "prometheus_rows", "clickhouse_rows"])
    for key in sorted(src.keys() | dst.keys()):
        w.writerow([*key, src[key], dst[key]])
print(json.dumps(summary, indent=2))
print("Evidence:", out.resolve())
