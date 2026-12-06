"""Read-only audit of the historical T1 series. Run from the project root."""
import csv
import json
import subprocess
from collections import Counter
from pathlib import Path

folder = Path("results/t1/20261104T095000Z")
original = json.loads((folder / "summary.json").read_text())
labels = original["labels"]
end = original["end_inclusive_epoch"]
prefix = ["kubectl", "--context", "kind-monitoring", "-n", "monitoring"]


def sql(statement):
    args = prefix + ["exec", "-i", "clickhouse-0", "--", "sh", "-c",
                     'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD"']
    result = subprocess.run(args, input=statement + " FORMAT JSONEachRow", text=True,
                            check=True, capture_output=True)
    return [json.loads(line) for line in result.stdout.splitlines()]


uuid = sql("SELECT toString(uuid) AS uuid FROM system.tables WHERE database='observability' AND name='prometheus_metrics'")[0]["uuid"]
tables = {k: f"observability.`.inner_id.{k}.{uuid}`" for k in ("tags", "samples")}
conditions = ["metric_name='container_memory_working_set_bytes'"] + [
    f"tags['{k}']='{v}'"
    for k, v in labels.items() if k != "__name__"]
where = " AND ".join(conditions)
tags = sql(f"SELECT toString(id) AS series_id, count() AS tag_rows, uniqExact(tags) AS tag_variants FROM {tables['tags']} WHERE {where} GROUP BY id")
rows = sql(f"""SELECT toUnixTimestamp64Milli(timestamp) AS ms, value, count() AS copies,
                      groupUniqArray(_part) AS parts
               FROM {tables['samples']}
               WHERE id IN (SELECT id FROM {tables['tags']} WHERE {where})
                 AND timestamp > toDateTime({end-600}) AND timestamp <= toDateTime({end})
               GROUP BY ms,value ORDER BY ms""")
with (folder / "comparison.csv").open() as f:
    view = {(int(r["timestamp_ms"]), float(r["value_bytes"])): int(r["clickhouse_rows"]) for r in csv.DictReader(f)}
base = {(int(r["ms"]), float(r["value"])): int(r["copies"]) for r in rows}
controls = sql(f"""SELECT metric_name, intDiv(toUnixTimestamp(timestamp),600)*600 AS bucket,
                   count() AS total, uniqExact((id,timestamp)) AS unique_keys,
                   uniqExact((id,timestamp,value)) AS distinct_samples
                   FROM {tables['samples']} AS s
                   INNER JOIN (SELECT DISTINCT id, metric_name FROM {tables['tags']}) AS t USING(id)
                   WHERE timestamp >= toDateTime({end-600}) AND timestamp < toDateTime({end+1200})
                   GROUP BY metric_name,bucket ORDER BY bucket,metric_name""")
report = dict(tags=tags, raw_matches_saved_view=(base==view), physical_rows=rows, controls=controls)
(folder / "trace.json").write_text(json.dumps(report, indent=2))
print("tags",tags,"raw_matches_saved_view",base==view,"multiplicities",Counter(base.values()))
for r in controls:
    print(r)
