"""T6 - Chu dong tao su co va do kha nang PHAT HIEN, CANH BAO, LUU TRU cua he thong.

Moi kich ban: tao loi -> theo doi Prometheus (/api/v1/alerts) -> kiem tra thong bao den ClickHouse
(observability.alert_events, do Alertmanager ghi qua webhook) -> go loi -> cho resolved.

Chay trong WSL:  python3 experiments/t6_chaos.py [ten_kich_ban ...]
  Mac dinh chay tat ca: pod (S1-S6 song song), clickhouse (S7), node (S8).
Ket qua: results/t6/<UTC>/result.json va summary.md
"""
import json, sys, time
from pathlib import Path
from common import *

NS_TEST = "chaos-test"
IMG = "busybox:1.36.1"


def pod(name, cmd, limits=None, image=IMG, volume=None, restart="Always"):
    lim = limits or {"cpu": "200m", "memory": "64Mi"}
    spec = {"restartPolicy": restart, "terminationGracePeriodSeconds": 1,
            "containers": [{"name": "app", "image": image, "command": ["sh", "-c", cmd],
                            "resources": {"requests": {"cpu": "10m", "memory": "16Mi"}, "limits": lim}}]}
    if volume:
        spec["volumes"] = [{"name": "data", "persistentVolumeClaim": {"claimName": volume}}]
        spec["containers"][0]["volumeMounts"] = [{"name": "data", "mountPath": "/data"}]
    return {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": name, "namespace": NS_TEST, "labels": {"chaos": name}}, "spec": spec}


PVC = {"apiVersion": "v1", "kind": "PersistentVolumeClaim", "metadata": {"name": "chaos-pvc", "namespace": NS_TEST},
       "spec": {"accessModes": ["ReadWriteOnce"], "storageClassName": "standard", "resources": {"requests": {"storage": "100Mi"}}}}

# ten, mo ta, alert mong doi, nhan de loc, cach tao loi (danh sach manifest hoac ham), cach go loi
SCENARIOS = {
    "S1_crashloop": dict(
        title="Pod bị lỗi, khởi động lại liên tục (CrashLoopBackOff)",
        expect=["PodCrashLooping"], match={"namespace": NS_TEST, "pod": "s1-crashloop"},
        objs=[pod("s1-crashloop", "echo 'app start'; sleep 3; echo 'fatal error' >&2; exit 1")]),
    "S2_imagepull": dict(
        title="Pod không kéo được image (ImagePullBackOff)",
        expect=["ContainerWaiting"], match={"namespace": NS_TEST, "pod": "s2-badimage"},
        objs=[pod("s2-badimage", "sleep 3600", image="busybox:9.9.9-khong-ton-tai")]),
    "S3_oomkilled": dict(
        title="Container vượt giới hạn bộ nhớ, bị OOMKilled",
        expect=["ContainerOOMKilled"], match={"namespace": NS_TEST, "pod": "s3-oom"},
        objs=[pod("s3-oom", "sleep 20; head -c 300m /dev/zero | tail", limits={"cpu": "200m", "memory": "64Mi"})]),
    "S4_cpu_high": dict(
        title="Container dùng CPU vượt 80% giới hạn",
        expect=["ContainerCPUHigh"], match={"namespace": NS_TEST, "pod": "s4-cpu"},
        objs=[pod("s4-cpu", "while :; do :; done", limits={"cpu": "200m", "memory": "32Mi"})]),
    "S5_memory_high": dict(
        title="Container dùng bộ nhớ vượt 85% giới hạn",
        expect=["ContainerMemoryHigh"], match={"namespace": NS_TEST, "pod": "s5-mem"},
        objs=[pod("s5-mem", "(head -c 118m /dev/zero; sleep 86400) | tail", limits={"cpu": "200m", "memory": "128Mi"})]),
    "S6_pvc_full": dict(
        title="PVC gần đầy (ghi 97 MiB vào PVC 100 MiB)",
        expect=["PVCAlmostFull", "PVCCriticallyFull"], match={"namespace": NS_TEST, "persistentvolumeclaim": "chaos-pvc"},
        objs=[PVC, pod("s6-pvc", "dd if=/dev/zero of=/data/fill bs=1M count=97 && sync && sleep 86400",
                       limits={"cpu": "200m", "memory": "32Mi"}, volume="chaos-pvc")]),
}
POD_SCENARIOS = list(SCENARIOS)
SCENARIOS["S7_clickhouse_down"] = dict(
    title="ClickHouse ngừng hoạt động (scale StatefulSet về 0)",
    expect=["ClickHouseUnavailable", "RemoteWriteToClickHouseLagging"], match={"namespace": "monitoring"})
SCENARIOS["S8_node_notready"] = dict(
    title="Node worker mất kết nối (dừng kubelet)",
    expect=["NodeNotReady"], match={"node": "monitoring-worker"})


def labels_match(a, match):
    return all(a["labels"].get(k) == v for k, v in match.items())


def alert_name_match(a, name, match):
    if a["labels"].get("alertname") != name:
        return False
    # Alert node/clickhouse khong co nhan pod -> chi so cac nhan co trong alert
    return all(a["labels"].get(k) == v for k, v in match.items() if k in a["labels"])


class Tracker:
    """Theo doi trang thai alert (pending/firing) theo thoi gian, poll moi 5 s."""
    def __init__(self, sc, t0):
        self.sc, self.t0 = sc, t0
        self.first = {n: {} for n in sc["expect"]}

    def poll(self):
        try:
            alerts = prom_alerts()
        except Exception:
            return
        now = utcnow()
        for n in self.sc["expect"]:
            for a in alerts:
                if alert_name_match(a, n, self.sc["match"]):
                    f = self.first[n]
                    f.setdefault("active_at", parse_ts(a.get("activeAt")))
                    if a["state"] == "firing" and "firing_seen" not in f:
                        f["firing_seen"] = now
                    f["value"] = a.get("value")

    def done(self):
        return all("firing_seen" in self.first[n] for n in self.sc["expect"])


def notif_times(names, since, status="firing", match=None):
    # Loc theo nhan cua kich ban (vd pod=s1-crashloop); nhan nao alert khong co thi bo qua
    cond = "".join(f" AND (labels['{k}'] = '{v}' OR NOT mapContains(labels, '{k}'))" for k, v in (match or {}).items())
    try:
        rows = ch_rows(f"""SELECT alertname, min(received_at) AS t, argMin(summary, received_at) AS summary
            FROM observability.alert_events WHERE status = '{status}' AND received_at >= toDateTime64('{iso(since)}', 3)
              AND alertname IN ({",".join(f"'{n}'" for n in names)}){cond} GROUP BY alertname FORMAT JSONEachRow""")
    except Exception:
        return {}
    return {r["alertname"]: (parse_ts(r["t"]), r["summary"]) for r in rows}


def run_pod_batch(names, log):
    kubectl("create", "namespace", NS_TEST, check=False)
    t0 = {}
    for n in names:
        for o in SCENARIOS[n]["objs"]:
            kubectl("apply", "-f", "-", input=json.dumps(o))
        t0[n] = utcnow(); log(f"{n}: inject at {iso(t0[n])}")
    trackers = {n: Tracker(SCENARIOS[n], t0[n]) for n in names}
    start = min(t0.values())
    end = time.time() + 900
    while time.time() < end:
        for tr in trackers.values(): tr.poll()
        notified_ok = all(all(e in notif_times(SCENARIOS[n]["expect"], t0[n], "firing", SCENARIOS[n]["match"]) for e in SCENARIOS[n]["expect"]) for n in names)             if all(tr.done() for tr in trackers.values()) else False
        if notified_ok:
            break
        time.sleep(5)
    # Bang chung luu tru: metric cua pod loi da nam trong ClickHouse
    evidence = ch_rows(f"""SELECT metric_name, tags['pod'] AS pod, count() AS samples, max(value) AS max_value
        FROM observability.metric_samples_unique
        WHERE tags['namespace'] = '{NS_TEST}' AND timestamp >= toDateTime64('{iso(start)}', 3)
          AND metric_name IN ('kube_pod_container_status_restarts_total','container_cpu_usage_seconds_total',
                              'container_memory_working_set_bytes','local_path_pvc_used_bytes','ALERTS')
        GROUP BY metric_name, pod ORDER BY pod, metric_name FORMAT JSONEachRow""")
    alerts_series = ch_rows(f"""SELECT tags['alertname'] AS alertname, tags['alertstate'] AS state, min(timestamp) AS first_seen
        FROM observability.metric_samples_unique WHERE metric_name = 'ALERTS' AND timestamp >= toDateTime64('{iso(start)}', 3)
          AND tags['namespace'] = '{NS_TEST}' GROUP BY alertname, state ORDER BY first_seen FORMAT JSONEachRow""")
    pods = kubectl("get", "pods", "-n", NS_TEST, "-o", "wide", check=False)
    log("pods:\n" + pods)
    t_clean = utcnow()
    kubectl("delete", "namespace", NS_TEST, "--wait=true", timeout=300, check=False)
    log(f"cleanup at {iso(t_clean)}")
    def all_resolved():
        return all(all(e in notif_times(SCENARIOS[n]["expect"], t_clean, "resolved", SCENARIOS[n]["match"]) for e in SCENARIOS[n]["expect"]) for n in names)
    wait(all_resolved, 480, 15)
    res = {}
    for n in names:
        sc = SCENARIOS[n]
        res[n] = summarize(n, t0[n], trackers[n], notif_times(sc["expect"], t0[n], "firing", sc["match"]),
                           notif_times(sc["expect"], t_clean, "resolved", sc["match"]), t_clean)
    return res, {"storage_evidence": evidence, "alerts_series": alerts_series, "pods": pods}


def summarize(n, t0, tr, notified, resolved, t_clean):
    out = {"title": SCENARIOS[n]["title"], "inject": iso(t0), "cleanup": iso(t_clean), "alerts": {}}
    for e in SCENARIOS[n]["expect"]:
        f = tr.first[e]
        nt = notified.get(e, (None, None))
        rs = resolved.get(e, (None, None))
        d = lambda t: round((t - t0).total_seconds()) if t else None
        out["alerts"][e] = {"pending_at": iso(f.get("active_at")), "firing_seen": iso(f.get("firing_seen")),
                            "notified_at": iso(nt[0]), "resolved_at": iso(rs[0]), "summary": nt[1],
                            "s_to_pending": d(f.get("active_at")), "s_to_firing": d(f.get("firing_seen")),
                            "s_to_notified": d(nt[0]), "s_resolve_after_cleanup": round((rs[0] - t_clean).total_seconds()) if rs[0] else None}
    return out


def ch_count(t_from, t_to):
    """So mau 'up' trong ClickHouse vs Prometheus cho cung cua so -> kiem tra mat du lieu."""
    w = int((t_to - t_from).total_seconds())
    p = prom_value(f"sum(count_over_time(up[{w}s]))", t_to.timestamp())
    c = int(chq(f"""SELECT count() FROM (SELECT DISTINCT tags, timestamp FROM observability.metric_samples
        WHERE metric_name = 'up' AND NOT isNaN(value) AND timestamp > toDateTime64({t_from.timestamp():.3f}, 3) AND timestamp <= toDateTime64({t_to.timestamp():.3f}, 3))""").strip())
    return int(p or 0), c


def run_clickhouse(log, down_s=240):
    sc = SCENARIOS["S7_clickhouse_down"]
    t0 = utcnow(); log(f"S7: scale clickhouse -> 0 at {iso(t0)}")
    kubectl("scale", "-n", "monitoring", "statefulset/clickhouse", "--replicas=0")
    tr = Tracker(sc, t0)
    end = time.time() + down_s
    while time.time() < end or not tr.done():
        tr.poll(); time.sleep(5)
        if time.time() > end + 300: break
    t_up = utcnow(); log(f"S7: scale clickhouse -> 1 at {iso(t_up)}")
    kubectl("scale", "-n", "monitoring", "statefulset/clickhouse", "--replicas=1")
    kubectl("wait", "-n", "monitoring", "--for=condition=Ready", "pod/clickhouse-0", "--timeout=300s", timeout=320)
    t_ready = utcnow()
    # Cho remote write gui bu
    lag_ok = wait(lambda: (prom_value('max(prometheus_remote_storage_highest_timestamp_in_seconds) - max(prometheus_remote_storage_queue_highest_sent_timestamp_seconds{remote_name="clickhouse"})') or 999) < 60, 600, 10)
    t_caught = utcnow()
    resolved = wait(lambda: (lambda r: r if all(e in r for e in sc["expect"]) else None)(notif_times(sc["expect"], t_up, "resolved", sc["match"])), 600, 10) or notif_times(sc["expect"], t_up, "resolved", sc["match"])
    notified = notif_times(sc["expect"], t0, "firing", sc["match"])
    time.sleep(60)
    # Cua so tu 2 phut truoc khi tat den luc ClickHouse san sang lai: so mau Prometheus scrape duoc
    # phai bang so mau ClickHouse nhan duoc (gui bu tu WAL) -> khong mat du lieu.
    from datetime import timedelta
    p, c = ch_count(t0 - timedelta(minutes=2), t_ready)
    out = summarize("S7_clickhouse_down", t0, tr, notified, resolved, t_up)
    out.update(clickhouse_down_s=round((t_ready - t0).total_seconds()), catch_up_s=round((t_caught - t_ready).total_seconds()),
               up_samples_prometheus=p, up_samples_clickhouse=c)
    log(f"S7 done: prom={p} ch={c}")
    return out


def run_node(log, max_down=200):
    sc = SCENARIOS["S8_node_notready"]
    t0 = utcnow(); log(f"S8: stop kubelet on monitoring-worker at {iso(t0)}")
    sh(["docker", "exec", "monitoring-worker", "systemctl", "stop", "kubelet"])
    tr = Tracker(sc, t0)
    t_notready = None
    end = time.time() + max_down
    try:
        while time.time() < end:
            tr.poll()
            if not t_notready:
                st = kubectl("get", "node", "monitoring-worker", "-o", "jsonpath={.status.conditions[?(@.type=='Ready')].status}", check=False)
                if st.strip() != "True": t_notready = utcnow(); log(f"S8: node NotReady at {iso(t_notready)}")
            if tr.done():
                time.sleep(15); break
            time.sleep(5)
    finally:
        t_up = utcnow(); log(f"S8: start kubelet at {iso(t_up)}")
        sh(["docker", "exec", "monitoring-worker", "systemctl", "start", "kubelet"])
    kubectl("wait", "--for=condition=Ready", "node/monitoring-worker", "--timeout=300s", timeout=320)
    t_ready = utcnow()
    kubectl("wait", "-n", "monitoring", "--for=condition=Ready", "pods", "--all", "--timeout=300s", timeout=320, check=False)
    resolved = wait(lambda: (lambda r: r if all(e in r for e in sc["expect"]) else None)(notif_times(sc["expect"], t_up, "resolved", sc["match"])), 600, 10) or notif_times(sc["expect"], t_up, "resolved", sc["match"])
    notified = notif_times(sc["expect"], t0, "firing", sc["match"])
    out = summarize("S8_node_notready", t0, tr, notified, resolved, t_up)
    out.update(node_notready_at=iso(t_notready), node_ready_again=iso(t_ready),
               s_to_notready=round((t_notready - t0).total_seconds()) if t_notready else None)
    return out


def main():
    want = sys.argv[1:] or ["pod", "clickhouse", "node"]
    run = Path(__file__).resolve().parent.parent / "results" / "t6" / utcnow().strftime("%Y%m%dT%H%M%SZ")
    run.mkdir(parents=True, exist_ok=True)
    logf = open(run / "run.log", "a")
    def log(m):
        line = f"[{iso(utcnow())}Z] {m}"; print(line, flush=True); logf.write(line + "\n"); logf.flush()
    result, extra = {}, {}
    pods = POD_SCENARIOS if "pod" in want else [w for w in want if w in POD_SCENARIOS]
    if pods:
        r, e = run_pod_batch(pods, log); result.update(r); extra["pod_batch"] = e
    if "clickhouse" in want:
        result["S7_clickhouse_down"] = run_clickhouse(log)
    if "node" in want:
        result["S8_node_notready"] = run_node(log)
    (run / "result.json").write_text(json.dumps({"result": result, "extra": extra}, indent=2, ensure_ascii=False, default=str))
    lines = ["| Kịch bản | Cảnh báo | Pending (s) | Firing (s) | Đã lưu thông báo (s) | Resolved sau gỡ lỗi (s) |", "|---|---|---|---|---|---|"]
    for n, r in result.items():
        for a, v in r["alerts"].items():
            lines.append(f"| {n} {r['title']} | {a} | {v['s_to_pending']} | {v['s_to_firing']} | {v['s_to_notified']} | {v['s_resolve_after_cleanup']} |")
    (run / "summary.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines)); print("RESULT_DIR", run)


if __name__ == "__main__":
    main()
