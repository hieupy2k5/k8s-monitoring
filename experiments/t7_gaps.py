"""T7 - Phat hien va giai thich cac khoang trong du lieu.

1) Tim khoang trong trong ClickHouse: hai lan scrape lien tiep (moi target 'up') cach nhau > 5 phut.
2) Doi chieu voi nhat ky nguon cua Windows (results/gaps/windows_power_events.csv, xuat bang PowerShell:
   Kernel-Power 506/507 = vao/ra Modern Standby, Kernel-General 13/12 = tat may/khoi dong).
3) Phan loai nguyen nhan theo ty le thoi gian khoang trong trung voi luc may ngu/tat.
Chay trong WSL: python3 experiments/t7_gaps.py
"""
import csv, json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from common import chq, parse_ts

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "results" / "gaps"

rows = chq("""SELECT prev_ts, ts, dateDiff('second', prev_ts, ts) AS s FROM (
  SELECT ts, lagInFrame(ts) OVER (ORDER BY ts ROWS BETWEEN 1 PRECEDING AND CURRENT ROW) AS prev_ts
  FROM (SELECT DISTINCT toDateTime(timestamp) AS ts FROM observability.metric_samples WHERE metric_name = 'up'))
WHERE prev_ts > toDateTime(0) AND dateDiff('second', prev_ts, ts) > 300 ORDER BY prev_ts""").strip().splitlines()
gaps = []
for r in rows:
    a, b, s = r.split("\t")
    gaps.append((parse_ts(a.replace(" ", "T")), parse_ts(b.replace(" ", "T")), int(s)))

ev = []
with open(OUT / "windows_power_events.csv", encoding="utf-8-sig") as f:
    for r in csv.DictReader(f):
        ev.append((datetime.strptime(r["utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc), r["kind"]))
# Cung thoi diem: su kien 'ra' (exit/boot) xep truoc su kien 'vao' (enter/shutdown)
ev.sort(key=lambda e: (e[0], 0 if e[1] in ('standby_exit', 'boot') else 1))

# Dung cac khoang may "khong hoat dong": standby_enter -> standby_exit, shutdown -> boot
inactive = []
start = None; kind = None
for t, k in ev:
    if k in ("standby_enter", "shutdown") and start is None:
        start, kind = t, ("ngủ (Modern Standby)" if k == "standby_enter" else "tắt máy")
    elif k in ("standby_exit", "boot") and start is not None:
        if k == "boot" and kind.startswith("ngủ"):
            kind = "ngủ rồi tắt máy"
        inactive.append((start, t, kind)); start = None

first_data = gaps[0][0] if gaps else None
result = []
for a, b, s in gaps:
    ov = 0; kinds = set()
    for x, y, k in inactive:
        o = (min(b, y) - max(a, x)).total_seconds()
        if o > 0: ov += o; kinds.add(k)
    ratio = ov / s
    if ratio >= 0.8:
        cause = "Máy " + (" / ".join(sorted(kinds)))
    elif ratio > 0.1:
        cause = "Một phần do máy " + " / ".join(sorted(kinds)) + "; phần còn lại cụm không chạy (Docker Desktop/WSL dừng)"
    else:
        cause = "Máy vẫn bật nhưng cụm không chạy (Docker Desktop/WSL dừng hoặc chưa khởi động lại cụm)"
    result.append({"start_utc": a.isoformat(), "end_utc": b.isoformat(), "minutes": round(s / 60, 1),
                   "overlap_with_sleep_or_off_pct": round(100 * ratio), "cause": cause})

total = sum(g[2] for g in gaps)
covered = sum(r["minutes"] * r["overlap_with_sleep_or_off_pct"] / 100 for r in result) * 60
summary = {"gaps": len(gaps), "total_gap_hours": round(total / 3600, 1),
           "gap_time_explained_by_sleep_or_shutdown_pct": round(100 * covered / total) if total else None,
           "gaps_mostly_sleep_or_off": sum(1 for r in result if r["overlap_with_sleep_or_off_pct"] >= 80)}
(OUT / "gaps.json").write_text(json.dumps({"summary": summary, "gaps": result}, indent=2, ensure_ascii=False))
tz = timezone(timedelta(hours=7))
lines = ["| # | Bắt đầu (giờ VN) | Kết thúc (giờ VN) | Thời lượng | Trùng lúc máy ngủ/tắt | Nguyên nhân |", "|---|---|---|---|---|---|"]
for i, r in enumerate(result, 1):
    a = datetime.fromisoformat(r["start_utc"]).astimezone(tz).strftime("%d/%m %H:%M")
    b = datetime.fromisoformat(r["end_utc"]).astimezone(tz).strftime("%d/%m %H:%M")
    m = r["minutes"]; d = f"{m:.0f} phút" if m < 120 else f"{m / 60:.1f} giờ"
    lines.append(f"| {i} | {a} | {b} | {d} | {r['overlap_with_sleep_or_off_pct']}% | {r['cause']} |")
(OUT / "gaps.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
print(json.dumps(summary, ensure_ascii=False)); print("\n".join(lines))
