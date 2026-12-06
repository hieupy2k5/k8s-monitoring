"""T8 - Kiem thu phat hien bat thuong.

1) Bao gia (false positive): dem so canh bao bat thuong da firing trong khoang thoi gian he thong chay
   binh thuong truoc khi kiem thu.
2) Tiem bat thuong vao workload demo/demo-api (da chay on dinh >= 80 phut lam du lieu nen) bang
   `kubectl exec` (khong khoi dong lai pod): CPU (vong lap ban) + bo nho (giu 150 MiB).
   Do thoi gian den khi pending/firing/da luu thong bao cua:
     - AnomalyContainerCPU / AnomalyContainerMemory   (z-score 1 gio, Prometheus)
     - LongTermBaselineAnomaly metric=cpu / memory    (robust z 7 ngay, ClickHouse)
3) Go bat thuong, do thoi gian resolved. Ghi so thong bao Telegram gui thanh cong/that bai (neu da cau hinh).
Chay trong WSL: python3 experiments/t8_anomaly.py [--quiet-hours N]
"""
import json, sys, time
from pathlib import Path
from common import *
from t6_chaos import Tracker, notif_times

NS = "demo"
CASES = {
    "realtime_cpu": dict(title="Đột biến CPU (z-score 1 giờ)", expect=["AnomalyContainerCPU"], match={"namespace": NS}),
    "realtime_mem": dict(title="Đột biến bộ nhớ (z-score 1 giờ)", expect=["AnomalyContainerMemory"], match={"namespace": NS}),
    "longterm_cpu": dict(title="CPU cao so với 7 ngày (ClickHouse)", expect=["LongTermBaselineAnomaly"], match={"namespace": NS, "metric": "cpu"}),
    "longterm_mem": dict(title="Bộ nhớ cao so với 7 ngày (ClickHouse)", expect=["LongTermBaselineAnomaly"], match={"namespace": NS, "metric": "memory"}),
}


def demo_pod():
    return kubectl("get", "pods", "-n", NS, "-l", "app=demo-api", "-o", "jsonpath={.items[0].metadata.name}").strip()


def ex(pod, cmd):
    return kubectl("exec", "-n", NS, pod, "--", "sh", "-c", cmd, check=False)


def am_counter(integration, failed=False):
    name = "alertmanager_notifications_failed_total" if failed else "alertmanager_notifications_total"
    return prom_value(f'sum({name}{{integration="{integration}"}})') or 0


def main():
    qh = float(sys.argv[sys.argv.index("--quiet-hours") + 1]) if "--quiet-hours" in sys.argv else 1.0
    run = Path(__file__).resolve().parent.parent / "results" / "t8" / utcnow().strftime("%Y%m%dT%H%M%SZ")
    run.mkdir(parents=True, exist_ok=True)
    logf = open(run / "run.log", "a")
    def log(m):
        line = f"[{iso(utcnow())}Z] {m}"; print(line, flush=True); logf.write(line + "\n"); logf.flush()
    res = {}

    # 1) Bao gia trong khoang chay binh thuong
    w = f"{int(qh * 3600)}s"
    fp = prom_api("/api/v1/query", query=f'count by (alertname, namespace, pod, workload, metric) (count_over_time(ALERTS{{detector!="",alertstate="firing"}}[{w}]))')["result"]
    series = prom_value(f'count(count_over_time(lab:container_cpu_cores:zscore[{w}])) + count(count_over_time(lab:container_memory_bytes:zscore[{w}]))')
    lt = prom_value(f'count(count_over_time(lab_longterm_anomaly_zscore[{w}]))')
    res["false_positive"] = {"window_hours": qh, "firing_alerts": [r["metric"] for r in fp],
                             "realtime_series_watched": series, "longterm_series_watched": lt}
    log(f"false positives in last {qh}h: {len(fp)} -> {[r['metric'] for r in fp]}; watched realtime={series} longterm={lt}")

    # 2) Tiem bat thuong
    pod = demo_pod()
    tg0 = (am_counter("telegram"), am_counter("telegram", True))
    before = {"cpu": prom_value(f'sum(lab:container_cpu_cores:rate2m{{namespace="{NS}"}})'),
              "mem": prom_value(f'sum(lab:container_memory_bytes{{namespace="{NS}"}})')}
    t0 = utcnow()
    ex(pod, "nohup sh -c 'while :; do :; done' >/dev/null 2>&1 &")
    ex(pod, "nohup sh -c '(head -c 150m /dev/zero; sleep 7200) | tail' >/dev/null 2>&1 &")
    log(f"inject on {pod} at {iso(t0)} (before: cpu={before['cpu']:.4f} core, mem={before['mem'] / 2**20:.1f} MiB)")
    trackers = {k: Tracker(c, t0) for k, c in CASES.items()}
    end = time.time() + 40 * 60
    while time.time() < end:
        for tr in trackers.values(): tr.poll()
        if all(tr.done() for tr in trackers.values()) and \
           all(c["expect"][0] in notif_times(c["expect"], t0, "firing", c["match"]) for c in CASES.values()):
            break
        time.sleep(10)
    log("all anomalies firing + notified; giu them 4 phut de chup dashboard")
    time.sleep(240)
    during = {"cpu": prom_value(f'sum(lab:container_cpu_cores:rate2m{{namespace="{NS}"}})'),
              "mem": prom_value(f'sum(lab:container_memory_bytes{{namespace="{NS}"}})'),
              "z_cpu": prom_value(f'max(lab:container_cpu_cores:zscore{{namespace="{NS}"}})'),
              "z_mem": prom_value(f'max(lab:container_memory_bytes:zscore{{namespace="{NS}"}})'),
              "z_lt_cpu": prom_value(f'max(lab_longterm_anomaly_zscore{{namespace="{NS}",metric="cpu"}})'),
              "z_lt_mem": prom_value(f'max(lab_longterm_anomaly_zscore{{namespace="{NS}",metric="memory"}})')}
    log(f"during: {json.dumps(during)}")

    # 3) Go bat thuong
    t_clean = utcnow()
    ex(pod, "pkill -f '[d]o :; done'; pkill -f '[s]leep 7200'; pkill tail; true")
    left = ex(pod, "ps")
    log("processes after cleanup: " + " | ".join(left.splitlines()))
    log(f"cleanup at {iso(t_clean)}")
    def all_resolved():
        return all(c["expect"][0] in notif_times(c["expect"], t_clean, "resolved", c["match"])
                   or c["expect"][0] not in [a["labels"]["alertname"] for a in prom_alerts() if all(a["labels"].get(k) == v for k, v in c["match"].items())]
                   for c in CASES.values())
    wait(all_resolved, 40 * 60, 20)

    for k, c in CASES.items():
        tr = trackers[k]; e = c["expect"][0]; f = tr.first[e]
        nt = notif_times(c["expect"], t0, "firing", c["match"]).get(e, (None, None))
        rs = notif_times(c["expect"], t_clean, "resolved", c["match"]).get(e, (None, None))
        auto = notif_times(c["expect"], t0, "resolved", c["match"]).get(e, (None, None))
        auto_s = round((auto[0] - t0).total_seconds()) if auto[0] and auto[0] < t_clean else None
        d = lambda t: round((t - t0).total_seconds()) if t else None
        fs = [x for x in (d(f.get("firing_seen")), d(nt[0])) if x is not None]
        res[k] = {"title": c["title"], "alert": e, "s_to_pending": d(f.get("active_at")), "s_to_firing": min(fs) if fs else None,
                  "s_to_notified": d(nt[0]), "s_resolve_after_cleanup": round((rs[0] - t_clean).total_seconds()) if rs[0] else None,
                  "summary": nt[1], "z_at_firing": f.get("value"),
                  "s_self_resolved_while_anomaly_persists": auto_s}
        log(f"{k}: {json.dumps(res[k], ensure_ascii=False, default=str)}")
    res["inject"] = {"pod": pod, "t0": iso(t0), "cleanup": iso(t_clean), "before": before, "during": during}
    win = int((utcnow() - t0).total_seconds()) + 60
    res["telegram"] = {"sent": round(prom_value(f'sum(increase(alertmanager_notifications_total{{integration="telegram"}}[{win}s]))') or 0),
                       "failed": round(prom_value(f'sum(increase(alertmanager_notifications_failed_total{{integration="telegram"}}[{win}s]))') or 0)}
    log(f"telegram notifications during test: {res['telegram']}")
    (run / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False, default=str))
    print("RESULT_DIR", run)


if __name__ == "__main__":
    main()
