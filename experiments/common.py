"""Ham dung chung cho cac kich ban kiem thu T5/T6 (chay trong WSL Ubuntu)."""
import json, subprocess, time, urllib.parse
from datetime import datetime, timezone

CTX = ["--context", "kind-monitoring"]
NS = ["-n", "monitoring"]
PROM_POD = "prometheus-monitoring-kube-prometheus-prometheus-0"
AM_POD = "alertmanager-monitoring-kube-prometheus-alertmanager-0"


def sh(cmd, input=None, check=True, timeout=600):
    r = subprocess.run(cmd, input=input, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f"{' '.join(cmd)} -> {r.returncode}: {r.stderr.strip()[:500]}")
    return r.stdout


def kubectl(*args, input=None, check=True, timeout=600):
    return sh(["kubectl", *CTX, *args], input=input, check=check, timeout=timeout)


def utcnow():
    return datetime.now(timezone.utc)


def iso(t):
    return t.strftime("%Y-%m-%d %H:%M:%S") if t else "-"


def prom_api(path, **params):
    q = ("?" + urllib.parse.urlencode(params)) if params else ""
    out = kubectl("get", "--raw", f"/api/v1/namespaces/monitoring/pods/{PROM_POD}:9090/proxy{path}{q}", timeout=60)
    return json.loads(out)["data"]


def prom_value(expr, at=None):
    p = {"query": expr}
    if at: p["time"] = f"{at:.3f}"
    r = prom_api("/api/v1/query", **p)["result"]
    return float(r[0]["value"][1]) if r else None


def prom_alerts():
    return prom_api("/api/v1/alerts")["alerts"]


def chq(sql, fmt="TSV", timeout=120):
    return kubectl("exec", "-i", *NS, "clickhouse-0", "--", "sh", "-c",
                   f'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --format {fmt}',
                   input=sql, timeout=timeout)


def ch_rows(sql):
    out = chq(sql, "JSONEachRow")
    return [json.loads(l) for l in out.splitlines() if l.strip()]


def parse_ts(s):
    if not s: return None
    s = s.replace("Z", "+00:00")
    if "." in s:  # cat phan le giay ve 6 chu so
        head, tail = s.split(".", 1)
        frac = "".join(ch for ch in tail if ch.isdigit())
        rest = tail[len(frac):]
        s = f"{head}.{frac[:6].ljust(6, '0')}{rest}"
    t = datetime.fromisoformat(s)
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def wait(cond, timeout, interval=5):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = cond()
            if v: return v
        except Exception:
            pass
        time.sleep(interval)
    return None
