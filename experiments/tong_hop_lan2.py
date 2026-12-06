"""Tong hop so lieu T5/T6/T7 + ClickHouse thanh bao-cao/data_lan2.json cho build_docx2.js.
Chay trong WSL: python3 experiments/tong_hop_lan2.py  [--t6 DIR ...] [--t5 DIR]
"""
import json, sys
from pathlib import Path
from common import chq

ROOT = Path(__file__).resolve().parent.parent
args = sys.argv[1:]


def pick(kind, flag):
    if flag in args:
        i = args.index(flag); out = []
        for a in args[i + 1:]:
            if a.startswith("--"): break
            out.append(ROOT / a)
        return out
    d = sorted((ROOT / "results" / kind).glob("*/result.json"))
    return [d[-1].parent] if d else []


RULES = [
    ("Node", "NodeNotReady", "Node không ở trạng thái Ready", "1 phút", "critical"),
    ("Node", "NodeExporterDown", "Không lấy được metrics từ node-exporter của node", "1 phút", "critical"),
    ("Node", "NodeCPUHigh", "CPU node > 85%", "5 phút", "warning"),
    ("Node", "NodeMemoryHigh", "RAM node > 90%", "5 phút", "warning"),
    ("Node", "NodeDiskAlmostFull", "Ổ đĩa /var của node đã dùng > 85%", "5 phút", "warning"),
    ("Pod", "PodCrashLooping", "Container ở trạng thái CrashLoopBackOff hoặc restart ≥ 3 lần trong 10 phút", "1 phút", "critical"),
    ("Pod", "ContainerOOMKilled", "Container vừa bị dừng do vượt giới hạn bộ nhớ (OOMKilled)", "ngay", "warning"),
    ("Pod", "ContainerWaiting", "Container không khởi động được: lỗi kéo image, lỗi cấu hình", "1 phút", "warning"),
    ("Pod", "PodNotRunning", "Pod ở trạng thái Pending/Failed/Unknown", "3 phút", "warning"),
    ("Pod", "ContainerCPUHigh", "CPU container > 80% giới hạn (limit)", "2 phút", "warning"),
    ("Pod", "ContainerMemoryHigh", "Bộ nhớ container > 85% giới hạn (limit)", "2 phút", "warning"),
    ("Lưu trữ", "PVCAlmostFull", "PVC đã dùng > 80% dung lượng", "1 phút", "warning"),
    ("Lưu trữ", "PVCCriticallyFull", "PVC đã dùng > 95% dung lượng", "1 phút", "critical"),
    ("Đường dữ liệu", "ClickHouseUnavailable", "ClickHouse không có bản sao sẵn sàng", "1 phút", "critical"),
    ("Đường dữ liệu", "RemoteWriteToClickHouseLagging", "Dữ liệu gửi sang ClickHouse chậm hơn 2 phút", "1 phút", "warning"),
]

HOW = {
    "S1_crashloop": ("S1", "Pod chạy 3 giây rồi thoát với mã lỗi 1"),
    "S2_imagepull": ("S2", "Pod dùng image không tồn tại"),
    "S3_oomkilled": ("S3", "Container giới hạn 64 MiB nhưng cấp phát 300 MiB"),
    "S4_cpu_high": ("S4", "Vòng lặp vô hạn trong container giới hạn 0,2 CPU"),
    "S5_memory_high": ("S5", "Giữ 118 MiB trong container giới hạn 128 MiB"),
    "S6_pvc_full": ("S6", "Ghi 97 MiB vào PVC 100 MiB"),
    "S7_clickhouse_down": ("S7", "Tắt ClickHouse (scale StatefulSet về 0) trong 4 phút"),
    "S8_node_notready": ("S8", "Dừng kubelet trên node worker"),
}

# Firing do bang poll moi ~5-10 s nen co the tre hon thoi diem thong bao da luu -> lay gia tri nho hon.
# ---- T6: gop nhieu lan chay, lan sau ghi de kich ban trung ten
chaos_res = {}
for d in pick("t6", "--t6"):
    chaos_res.update(json.loads((d / "result.json").read_text())["result"])
chaos = []
for k in sorted(chaos_res, key=lambda x: int(x.split("_")[0][1:])):
    r = chaos_res[k]
    sid, how = HOW[k]
    for a, v in r["alerts"].items():
        chaos.append({"id": sid, "how": how, "alert": a, "pending": v["s_to_pending"], "firing": min(x for x in (v["s_to_firing"], v["s_to_notified"]) if x is not None) if (v["s_to_firing"] or v["s_to_notified"]) else None,
                      "notified": v["s_to_notified"], "resolved": v["s_resolve_after_cleanup"], "raw": v})
    if k == "S7_clickhouse_down":
        chaos[-1]["extra"] = {x: r.get(x) for x in ("clickhouse_down_s", "catch_up_s", "up_samples_prometheus", "up_samples_clickhouse")}
    if k == "S8_node_notready":
        chaos[-1]["extra"] = {x: r.get(x) for x in ("s_to_notready", "node_notready_at", "node_ready_again")}

def recount(r):
    """Dem lai so mau 'up' quanh lan restart, bo staleness marker (NaN) ma Prometheus ghi khi series bien mat."""
    from datetime import datetime, timedelta, timezone
    from common import prom_value
    P = lambda x: datetime.strptime(x, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    a, b = P(r["restart_at"]) - timedelta(minutes=3), P(r["ready_at"]) + timedelta(seconds=60)
    c = int(chq(f"""SELECT count() FROM (SELECT DISTINCT tags, timestamp FROM observability.metric_samples WHERE metric_name='up' AND NOT isNaN(value)
        AND timestamp > toDateTime64({a.timestamp():.3f},3) AND timestamp <= toDateTime64({b.timestamp():.3f},3))""").strip())
    p = prom_value(f"sum(count_over_time(up[{int((b - a).total_seconds())}s]))", b.timestamp())
    return {"prometheus": int(p), "clickhouse": c}


# ---- T5
NAMES = {"prometheus": "Prometheus", "clickhouse": "ClickHouse", "grafana": "Grafana", "alertmanager": "Alertmanager", "cluster": "Cả cụm (2 node)"}
restart = []
t5 = pick("t5", "--t5")
_old = json.loads((ROOT / "bao-cao" / "data_lan2.json").read_text()) if (ROOT / "bao-cao" / "data_lan2.json").exists() else {}
if t5 and _old.get("restart") and "--recount" not in args:
    # Prometheus chi giu 3 ngay -> khong dem lai duoc cua so cu; dung so lieu da tong hop truoc do
    restart = _old["restart"]
elif t5:
    for k, r in json.loads((t5[0] / "result.json").read_text()).items():
        dk = r["data_kept"]
        kept = []
        if k in ("prometheus", "cluster"): kept.append("Prometheus: " + ("giữ nguyên" if dk["prom_samples_before_cut_same"] else "CÓ THAY ĐỔI"))
        kept.append("ClickHouse: " + ("giữ nguyên" if dk["ch_samples_before_cut_kept"] else "MẤT"))
        if k in ("grafana", "cluster"): kept.append("Grafana: " + ("giữ nguyên" if dk["grafana_same"] else "khác"))
        if k in ("alertmanager", "cluster"): kept.append("Silence: " + ("còn" if dk["am_silence_kept"] else "mất"))
        w = recount(r)
        gap = r.get("scrape_gap_s")
        note = "Không lỡ lần scrape nào (chu kỳ 30 s)" if gap and gap <= 31 else (f"Gián đoạn scrape {gap:.0f} s (lỡ 1 lần)" if gap else "")
        if w["prometheus"] > w["clickhouse"]:
            note += f"; ClickHouse thiếu {w['prometheus'] - w['clickhouse']} mẫu lấy 2 s trước khi tắt, chưa kịp gửi"
        restart.append({"name": NAMES[k], "down": f"{r['downtime_s']} s", "kept": "\n".join(kept),
                        "window": f"{w['prometheus']} / {w['clickhouse']}", "note": note, "raw": r})

# ---- T7 gaps
g = json.loads((ROOT / "results" / "gaps" / "gaps.json").read_text())
groups = {}
for x in g["gaps"]:
    c = x["cause"]
    key = ("Máy ngủ hoặc tắt (≥ 80% thời gian trùng nhật ký Windows)" if x["overlap_with_sleep_or_off_pct"] >= 80 else
           "Một phần do máy ngủ/tắt, phần còn lại máy đã bật nhưng chưa chạy cụm" if x["overlap_with_sleep_or_off_pct"] > 10 else
           "Máy bật nhưng cụm không chạy (Docker Desktop chưa mở/đã tắt)")
    e = groups.setdefault(key, {"cause": key, "count": 0, "min": 0})
    e["count"] += 1; e["min"] += x["minutes"]
for e in groups.values():
    e["total"] = f"{e['min'] / 60:.1f} giờ"
g["groups"] = list(groups.values())

# ---- Storage
st = chq("""SELECT sum(rows), sum(bytes_on_disk) FROM system.parts WHERE database='observability' AND active AND table LIKE '.inner_id.samples.%'""").split()
rows, by = int(st[0]), int(st[1])
storage = {"samples": f"{rows:,}".replace(",", "."), "bytes_per_sample": f"{by / rows:.1f}".replace(".", ",")}

# ---- T8 phat hien bat thuong (lan chay cuoi cung)
anomaly = None
t8 = pick("t8", "--t8")
if t8:
    import re
    r = json.loads((t8[0] / "result.json").read_text())
    def zsum(x):
        m = re.search(r"z = ([0-9.]+)\)", x.get("summary") or "")
        return m.group(1).replace(".", ",") if m else ""
    cases = []
    for k in ("realtime_cpu", "realtime_mem", "longterm_cpu", "longterm_mem"):
        x = r[k]
        res = x["s_resolve_after_cleanup"]
        if res is None and x.get("s_self_resolved_while_anomaly_persists"):
            res = f"tự hết sau {x['s_self_resolved_while_anomaly_persists']} s*"
        cases.append({"title": x["title"], "alert": x["alert"], "pending": x["s_to_pending"], "firing": x["s_to_firing"],
                      "notified": x["s_to_notified"], "resolved": res, "z": zsum(x)})
    anomaly = {"cases": cases, "fp": r["false_positive"], "telegram": r["telegram"], "inject": r["inject"]}

data = {"rules": [dict(zip(("group", "alert", "cond", "for", "sev"), r)) for r in RULES], "chaos": chaos, "restart": restart,
        "gaps": g, "storage": storage, "restart_conclusion": "", "chaos_conclusion": "", "anomaly": anomaly}
out = ROOT / "bao-cao" / "data_lan2.json"
old = json.loads(out.read_text()) if out.exists() else {}
for k in ("restart_conclusion", "chaos_conclusion"):  # giu phan nhan xet viet tay
    data[k] = old.get(k, "")
if anomaly and old.get("anomaly"):
    for k in ("method", "conclusion", "fig_realtime", "fig_longterm", "fig_telegram"):
        if k in old["anomaly"]: anomaly[k] = old["anomaly"][k]
out.write_text(json.dumps(data, indent=1, ensure_ascii=False))
print(json.dumps({k: data[k] for k in ("chaos", "restart")}, indent=1, ensure_ascii=False, default=str)[:6000])
print(storage, g["summary"], [(e["cause"], e["count"], e["total"]) for e in g["groups"]])
