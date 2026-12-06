"""T5 - Kha nang duy tri du lieu khi cac thanh phan khoi dong lai.

Lan luot xoa pod (Kubernetes tao lai) cua: Prometheus, ClickHouse, Grafana, Alertmanager; cuoi cung
khoi dong lai ca 2 node kind (mo phong tat/bat may). Voi moi lan:
  - thoi gian gian doan (xoa -> Ready),
  - du lieu cu con nguyen khong (Prometheus: mau cu nhat + so series; ClickHouse: so mau truoc moc;
    Grafana: dashboard + datasource; Alertmanager: silence),
  - du lieu trong luc gian doan: so mau 'up' Prometheus vs ClickHouse cho cua so bao quanh lan restart.
Chay trong WSL: python3 experiments/t5_restart.py [prometheus clickhouse grafana alertmanager cluster]
"""
import json, subprocess, sys, time
from datetime import timedelta
from pathlib import Path
from common import *

UUID = "0da4deb3-57f6-4edb-8852-e02078572ea9"
GF_PORT = 13002


def grafana_state():
    user = kubectl("get", "secret", "-n", "monitoring", "monitoring-grafana", "-o", "jsonpath={.data.admin-user}")
    pw = kubectl("get", "secret", "-n", "monitoring", "monitoring-grafana", "-o", "jsonpath={.data.admin-password}")
    import base64
    user, pw = base64.b64decode(user).decode(), base64.b64decode(pw).decode()
    pf = subprocess.Popen(["kubectl", *CTX, "-n", "monitoring", "port-forward", "svc/monitoring-grafana", f"{GF_PORT}:80"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        def get(p):
            return json.loads(sh(["curl", "-sf", "-u", f"{user}:{pw}", f"http://127.0.0.1:{GF_PORT}{p}"], timeout=20))
        d = wait(lambda: get("/api/search?type=dash-db"), 60, 2) or []
        ds = get("/api/datasources")
        return {"dashboards": len(d), "ui_dashboards": sorted(x["title"] for x in d if "ClickHouse" in x["title"] or "Lab" in x["title"]),
                "datasources": sorted(x["name"] for x in ds)}
    finally:
        pf.terminate()


def am_silences():
    out = kubectl("get", "--raw", f"/api/v1/namespaces/monitoring/pods/{AM_POD}:9093/proxy/api/v2/silences")
    return sorted(s["id"] for s in json.loads(out) if s["status"]["state"] == "active")


def snapshot(cut):
    """Trang thai du lieu tai moc `cut` (chi tinh du lieu truoc moc -> phai giu nguyen sau restart)."""
    s = {}
    try:
        s["prom_oldest"] = prom_value("min(prometheus_tsdb_lowest_timestamp_seconds)")
        s["prom_series"] = prom_value("prometheus_tsdb_head_series")
        s["prom_up_samples_24h_before_cut"] = prom_value("sum(count_over_time(up[1h]))", cut.timestamp())
    except Exception as e:
        s["prom_error"] = str(e)[:200]
    try:
        s["ch_samples_before_cut"] = int(chq(f"SELECT count() FROM observability.`.inner_id.samples.{UUID}` WHERE timestamp <= toDateTime64({cut.timestamp():.3f}, 3)").strip())
        s["ch_alert_events"] = int(chq("SELECT count() FROM observability.alert_events").strip())
    except Exception as e:
        s["ch_error"] = str(e)[:200]
    try:
        s["grafana"] = grafana_state()
    except Exception as e:
        s["grafana_error"] = str(e)[:200]
    try:
        s["am_silences"] = am_silences()
    except Exception as e:
        s["am_error"] = str(e)[:200]
    return s


TARGETS = {
    "prometheus": ("pod", "prometheus-monitoring-kube-prometheus-prometheus-0"),
    "clickhouse": ("pod", "clickhouse-0"),
    "grafana": ("deploy", "monitoring-grafana"),
    "alertmanager": ("pod", "alertmanager-monitoring-kube-prometheus-alertmanager-0"),
}


def restart(name, log):
    t0 = utcnow()
    if name == "cluster":
        sh(["docker", "restart", "monitoring-worker", "monitoring-control-plane"], timeout=300)
        wait(lambda: kubectl("get", "nodes", timeout=20), 300, 5)
        kubectl("wait", "--for=condition=Ready", "nodes", "--all", "--timeout=300s", timeout=320)
        kubectl("wait", "-n", "monitoring", "--for=condition=Ready", "pods", "--all", "--timeout=600s", timeout=620)
    else:
        kind, obj = TARGETS[name]
        if kind == "pod":
            kubectl("delete", "pod", "-n", "monitoring", obj, "--wait=true", timeout=300)
            time.sleep(3)
            kubectl("wait", "-n", "monitoring", "--for=condition=Ready", f"pod/{obj}", "--timeout=600s", timeout=620)
        else:
            kubectl("rollout", "restart", "-n", "monitoring", f"deploy/{obj}")
            kubectl("rollout", "status", "-n", "monitoring", f"deploy/{obj}", "--timeout=600s", timeout=620)
    t1 = utcnow()
    log(f"{name}: restart {iso(t0)} -> ready {iso(t1)} ({(t1 - t0).total_seconds():.0f}s)")
    return t0, t1


def gap_in_prom(t0, t1):
    """Khoang cach lon nhat giua 2 lan scrape lien tiep (giay) cua target kube-state-metrics quanh lan restart,
    tinh tren du lieu da luu trong ClickHouse (scrape interval binh thuong = 30 s)."""
    a, b = (t0 - timedelta(minutes=2)).timestamp(), (t1 + timedelta(minutes=2)).timestamp()
    out = chq(f"""SELECT max(d) FROM (SELECT dateDiff('millisecond', lagInFrame(ts) OVER (ORDER BY ts ROWS BETWEEN 1 PRECEDING AND CURRENT ROW), ts) / 1000 AS d
        FROM (SELECT DISTINCT timestamp AS ts FROM observability.metric_samples WHERE metric_name = 'up' AND tags['job'] = 'kube-state-metrics'
              AND timestamp BETWEEN toDateTime64({a:.3f}, 3) AND toDateTime64({b:.3f}, 3))) WHERE d < 1e9""").strip()
    return float(out) if out and out not in ("\\N", "nan") else None


def up_compare(t_from, t_to):
    w = int((t_to - t_from).total_seconds())
    p = prom_value(f"sum(count_over_time(up[{w}s]))", t_to.timestamp())
    c = int(chq(f"""SELECT count() FROM (SELECT DISTINCT tags, timestamp FROM observability.metric_samples
        WHERE metric_name = 'up' AND NOT isNaN(value) AND timestamp > toDateTime64({t_from.timestamp():.3f}, 3) AND timestamp <= toDateTime64({t_to.timestamp():.3f}, 3))""").strip())
    return int(p or 0), c


def main():
    want = sys.argv[1:] or ["prometheus", "clickhouse", "grafana", "alertmanager", "cluster"]
    run = Path(__file__).resolve().parent.parent / "results" / "t5" / utcnow().strftime("%Y%m%dT%H%M%SZ")
    run.mkdir(parents=True, exist_ok=True)
    logf = open(run / "run.log", "a")
    def log(m):
        line = f"[{iso(utcnow())}Z] {m}"; print(line, flush=True); logf.write(line + "\n"); logf.flush()
    # Silence mau de kiem tra Alertmanager giu trang thai qua restart (PVC)
    sil = kubectl("exec", "-n", "monitoring", AM_POD, "-c", "alertmanager", "--", "amtool", "silence", "add",
                  "alertname=T5PersistenceCheck", "--duration=24h", "--comment=T5 kiem tra silence ton tai qua restart",
                  "--author=t5", "--alertmanager.url=http://localhost:9093").strip()
    log(f"created silence {sil}")
    results = {}
    for name in want:
        cut = utcnow() - timedelta(seconds=60)
        before = snapshot(cut)
        t0, t1 = restart(name, log)
        time.sleep(90)  # cho scrape/remote write on dinh lai
        after = snapshot(cut)
        wait(lambda: (prom_value('max(prometheus_remote_storage_highest_timestamp_in_seconds) - max(prometheus_remote_storage_queue_highest_sent_timestamp_seconds{remote_name="clickhouse"})') or 999) < 60, 600, 10)
        p, c = up_compare(t0 - timedelta(minutes=3), t1 + timedelta(seconds=60))
        r = {"restart_at": iso(t0), "ready_at": iso(t1), "downtime_s": round((t1 - t0).total_seconds()),
             "before": before, "after": after, "scrape_gap_s": gap_in_prom(t0, t1),
             "window_up_samples": {"prometheus": p, "clickhouse": c}}
        r["data_kept"] = {
            "prom_oldest_same": before.get("prom_oldest") == after.get("prom_oldest") or (after.get("prom_oldest") or 1e18) <= (before.get("prom_oldest") or 0) + 1,
            "prom_samples_before_cut_same": before.get("prom_up_samples_24h_before_cut") == after.get("prom_up_samples_24h_before_cut"),
            "ch_samples_before_cut_kept": (after.get("ch_samples_before_cut") or 0) >= (before.get("ch_samples_before_cut") or 0),
            "grafana_same": before.get("grafana") == after.get("grafana"),
            "am_silence_kept": sil in (after.get("am_silences") or []),
        }
        log(f"{name}: {json.dumps(r['data_kept'])} window prom={p} ch={c} gap={r['scrape_gap_s']}")
        results[name] = r
    kubectl("exec", "-n", "monitoring", AM_POD, "-c", "alertmanager", "--", "amtool", "silence", "expire", sil,
            "--alertmanager.url=http://localhost:9093", check=False)
    (run / "result.json").write_text(json.dumps(results, indent=2, ensure_ascii=False, default=str))
    print("RESULT_DIR", run)


if __name__ == "__main__":
    main()
