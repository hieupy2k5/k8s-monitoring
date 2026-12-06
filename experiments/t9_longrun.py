"""T9 - Danh gia khi he thong chay lien tuc nhieu gio (khong tao loi).

Tren cua so [--from, now] (UTC, mac dinh 24 gio gan nhat):
  1) Canh bao: so lan firing theo ten (tu ClickHouse alert_events) -> moi canh bao trong luc khong tao
     loi deu la bao gia hoac su co that; tach rieng nhom bat thuong (detector).
  2) Do day du du lieu theo tung gio: so mau 'up' Prometheus vs ClickHouse (bo staleness marker).
     Prometheus chi giu 3 ngay nen cua so toi da ~70 gio.
  3) Khoang trong du lieu (> 2 phut) va do tre remote write.
  4) Tai nguyen trung binh cua cac thanh phan giam sat.
Chay trong WSL: python3 experiments/t9_longrun.py [--from 2026-11-25T17:00:00] [--to 2026-11-26T00:00:00]  (gio UTC)
Danh gia nhieu dem: chay moi dem mot lan roi cong ket qua (tong_hop_lap.py doc tat ca results/t9/*).
"""
import json, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from common import *

args = sys.argv[1:]
end = (datetime.fromisoformat(args[args.index("--to") + 1]).replace(tzinfo=timezone.utc)
       if "--to" in args else utcnow().replace(minute=0, second=0, microsecond=0))
start = (datetime.fromisoformat(args[args.index("--from") + 1]).replace(tzinfo=timezone.utc)
         if "--from" in args else end - timedelta(hours=24))
hours = int((end - start).total_seconds() // 3600)
run = Path(__file__).resolve().parent.parent / "results" / "t9" / utcnow().strftime("%Y%m%dT%H%M%SZ")
run.mkdir(parents=True, exist_ok=True)
S, E = f"toDateTime64('{iso(start)}', 3)", f"toDateTime64('{iso(end)}', 3)"
res = {"window": {"from": iso(start), "to": iso(end), "hours": hours}}

# 1) Canh bao firing trong cua so
rows = ch_rows(f"""SELECT alertname, if(labels['detector'] != '', labels['detector'], '-') AS detector, severity,
        count() AS notifications, uniqExact(fingerprint, starts_at) AS incidents,
        groupUniqArray(10)(if(pod != '', concat(namespace, '/', pod), if(labels['workload'] != '', concat(namespace, '/', labels['workload']), node))) AS targets
    FROM observability.alert_events WHERE status = 'firing' AND received_at >= {S} AND received_at < {E}
    GROUP BY alertname, detector, severity ORDER BY incidents DESC FORMAT JSONEachRow""")
res["alerts"] = rows
res["anomaly_alerts_per_day"] = round(sum(r["incidents"] for r in rows if r["detector"] != "-") / max(hours, 1) * 24, 2)
res["all_lab_alerts_per_day"] = round(sum(r["incidents"] for r in rows) / max(hours, 1) * 24, 2)

# 2) Do day du theo gio
comp = []
for h in range(hours):
    a = start + timedelta(hours=h); b = a + timedelta(hours=1)
    p = prom_value("sum(count_over_time(up[1h]))", b.timestamp())
    c = int(chq(f"""SELECT count() FROM (SELECT DISTINCT tags, timestamp FROM observability.metric_samples
        WHERE metric_name = 'up' AND NOT isNaN(value) AND timestamp > toDateTime64({a.timestamp():.3f}, 3)
          AND timestamp <= toDateTime64({b.timestamp():.3f}, 3))""").strip())
    comp.append({"hour": iso(a), "prometheus": int(p or 0), "clickhouse": c})
tp = sum(x["prometheus"] for x in comp); tc = sum(x["clickhouse"] for x in comp)
res["completeness"] = {"prometheus_samples": tp, "clickhouse_samples": tc,
                       "ratio_pct": round(100 * tc / tp, 3) if tp else None,
                       "hours_with_data": sum(1 for x in comp if x["prometheus"] > 0),
                       "hours_mismatch": [x for x in comp if x["prometheus"] != x["clickhouse"]]}

# 3) Khoang trong va do tre
gaps = ch_rows(f"""SELECT prev_ts AS gap_start, ts AS gap_end, dateDiff('second', prev_ts, ts) AS seconds FROM (
      SELECT ts, lagInFrame(ts) OVER (ORDER BY ts ROWS BETWEEN 1 PRECEDING AND CURRENT ROW) AS prev_ts
      FROM (SELECT DISTINCT toDateTime(timestamp) AS ts FROM observability.metric_samples
            WHERE metric_name = 'up' AND timestamp >= {S} AND timestamp < {E}))
    WHERE prev_ts > toDateTime(0) AND dateDiff('second', prev_ts, ts) > 120 FORMAT JSONEachRow""")
res["gaps_over_2min"] = gaps
w = f"{hours}h"
lag = 'max(prometheus_remote_storage_queue_highest_timestamp_seconds) - max(prometheus_remote_storage_queue_highest_sent_timestamp_seconds{remote_name="clickhouse"})'
res["remote_write"] = {
    "lag_avg_s": prom_value(f"avg_over_time(({lag})[{w}:1m])", end.timestamp()),
    "lag_max_s": prom_value(f"max_over_time(({lag})[{w}:1m])", end.timestamp()),
    "failed_samples": prom_value(f'sum(increase(prometheus_remote_storage_samples_failed_total{{remote_name="clickhouse"}}[{w}]))', end.timestamp()),
    "retried_samples": prom_value(f'sum(increase(prometheus_remote_storage_samples_retried_total{{remote_name="clickhouse"}}[{w}]))', end.timestamp()),
}

# 4) Tai nguyen
q = {}
for c in ("prometheus", "clickhouse", "grafana", "alertmanager"):
    q[c] = {"cpu_cores_avg": prom_value(f'sum(rate(container_cpu_usage_seconds_total{{namespace="monitoring",container="{c}"}}[{w}]))', end.timestamp()),
            "mem_mib_avg": (prom_value(f'sum(avg_over_time(container_memory_working_set_bytes{{namespace="monitoring",container="{c}"}}[{w}]))', end.timestamp()) or 0) / 2**20}
res["resources"] = q
res["telegram"] = {"sent": prom_value(f'sum(increase(alertmanager_notifications_total{{integration="telegram"}}[{w}]))', end.timestamp()),
                   "failed": prom_value(f'sum(increase(alertmanager_notifications_failed_total{{integration="telegram"}}[{w}]))', end.timestamp())}

(run / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False, default=str))
print(json.dumps({k: v for k, v in res.items() if k != "completeness"} | {"completeness": {k: v for k, v in res["completeness"].items() if k != "hours_mismatch"}},
                 indent=1, ensure_ascii=False, default=str)[:5000])
print("RESULT_DIR", run)
