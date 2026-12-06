"""Tong hop cac lan lap T6 (su co) va T8 (bat thuong): trung binh, do lech chuan, min, max.
Chay: python3 experiments/tong_hop_lap.py --since 20261125   (chi lay cac thu muc ket qua tu ngay do)
Ghi: results/repeat_summary.json va in bang markdown.
"""
import json, statistics as st, sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
since = sys.argv[sys.argv.index("--since") + 1] if "--since" in sys.argv else "0"


def runs(kind):
    return [d for d in sorted((ROOT / "results" / kind).glob("*/result.json")) if d.parent.name >= since and not (d.parent / "INVALID.txt").exists()]


def stat(v):
    v = [x for x in v if isinstance(x, (int, float))]
    if not v: return None
    return {"n": len(v), "mean": round(st.mean(v), 1), "sd": round(st.stdev(v), 1) if len(v) > 1 else 0.0, "min": min(v), "max": max(v)}


t6 = defaultdict(lambda: defaultdict(list))
for f in runs("t6"):
    r = json.loads(f.read_text(encoding="utf-8"))["result"]
    for sc, x in r.items():
        for a, v in x["alerts"].items():
            fs = [y for y in (v.get("s_to_firing"), v.get("s_to_notified")) if y is not None]
            for k, val in (("pending", v.get("s_to_pending")), ("firing", min(fs) if fs else None),
                           ("notified", v.get("s_to_notified")), ("resolved", v.get("s_resolve_after_cleanup"))):
                t6[(sc, a)][k].append(val)
        if sc == "S7_clickhouse_down":
            t6[(sc, "_data")]["lost_samples"].append((x.get("up_samples_prometheus") or 0) - (x.get("up_samples_clickhouse") or 0))
t8 = defaultdict(lambda: defaultdict(list))
fp = []
for f in runs("t8"):
    r = json.loads(f.read_text(encoding="utf-8"))
    fp.append(len(r["false_positive"]["firing_alerts"]))
    for k in ("realtime_cpu", "realtime_mem", "longterm_cpu", "longterm_mem"):
        x = r[k]
        fs = [y for y in (x.get("s_to_firing"), x.get("s_to_notified")) if y is not None]
        t8[k]["pending"].append(x.get("s_to_pending")); t8[k]["firing"].append(min(fs) if fs else None)
        t8[k]["notified"].append(x.get("s_to_notified")); t8[k]["resolved"].append(x.get("s_resolve_after_cleanup"))
        t8[k]["self_resolved"].append(x.get("s_self_resolved_while_anomaly_persists"))
        t8[k]["detected"].append(1 if fs else 0)
    t8["telegram"]["sent"].append(r["telegram"]["sent"]); t8["telegram"]["failed"].append(r["telegram"]["failed"])

out = {"t6": {f"{a}|{b}": {k: stat(v) for k, v in d.items()} for (a, b), d in t6.items()},
       "t8": {a: {k: stat(v) for k, v in d.items()} for a, d in t8.items()},
       "t8_false_positive_runs": fp, "runs": {"t6": len(runs("t6")), "t8": len(runs("t8"))}}
# T9: chay lien tuc khong tao loi (cong tat ca cac cua so)
t9w = []
for f in runs("t9"):
    r = json.loads(f.read_text(encoding="utf-8"))
    lab = [a for a in r["alerts"] if a["alertname"] != "NodeClockNotSynchronising"]
    t9w.append({"from": r["window"]["from"], "to": r["window"]["to"], "hours": r["window"]["hours"],
                "anomaly_incidents": sum(a["incidents"] for a in r["alerts"] if a["detector"] != "-"),
                "lab_incidents": sum(a["incidents"] for a in lab),
                "default_rule_incidents": sum(a["incidents"] for a in r["alerts"] if a not in lab),
                "alerts": [(a["alertname"], a["incidents"], a["targets"]) for a in r["alerts"]],
                "prom": r["completeness"]["prometheus_samples"], "ch": r["completeness"]["clickhouse_samples"],
                "gaps": len(r["gaps_over_2min"]), "lag_avg": r["remote_write"]["lag_avg_s"], "lag_max": r["remote_write"]["lag_max_s"],
                "failed": r["remote_write"]["failed_samples"], "tg_sent": r["telegram"]["sent"], "tg_failed": r["telegram"]["failed"],
                "res": {k: (round(v["cpu_cores_avg"], 3), round(v["mem_mib_avg"])) for k, v in r["resources"].items()}})
H = sum(w["hours"] for w in t9w)
out["t9"] = {"windows": t9w, "hours": H,
             "anomaly_per_day": round(24 * sum(w["anomaly_incidents"] for w in t9w) / H, 2) if H else None,
             "lab_per_day": round(24 * sum(w["lab_incidents"] for w in t9w) / H, 2) if H else None,
             "completeness_pct": round(100 * sum(w["ch"] for w in t9w) / sum(w["prom"] for w in t9w), 3) if t9w else None,
             "samples": [sum(w["prom"] for w in t9w), sum(w["ch"] for w in t9w)],
             "lag_avg": round(sum(w["lag_avg"] * w["hours"] for w in t9w) / H, 1) if H else None,
             "lag_max": max((w["lag_max"] for w in t9w), default=None)}
(ROOT / "results" / "repeat_summary.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
print("T9:", json.dumps({k: v for k, v in out["t9"].items() if k != "windows"}, ensure_ascii=False))
for w in t9w: print(" ", w["from"], "->", w["to"], w["hours"], "h", w["alerts"], w["prom"], w["ch"])
fmt = lambda s: "–" if not s else (f"{s['mean']} ± {s['sd']}" if s["n"] > 1 else f"{s['mean']}")
print(f"T6: {out['runs']['t6']} lan, T8: {out['runs']['t8']} lan")
print("| Kich ban | Canh bao | Pending | Firing | Da luu | Resolved |\n|---|---|---|---|---|---|")
for k, d in out["t6"].items():
    if k.endswith("_data"): print(f"| {k} | mat mau: {d['lost_samples']} |"); continue
    sc, a = k.split("|"); print(f"| {sc} | {a} | {fmt(d.get('pending'))} | {fmt(d.get('firing'))} | {fmt(d.get('notified'))} | {fmt(d.get('resolved'))} |")
for k, d in out["t8"].items():
    print(k, {kk: fmt(v) for kk, v in d.items()})
print("bao gia T8 (so canh bao bat thuong trong 30 phut truoc moi lan):", fp)
