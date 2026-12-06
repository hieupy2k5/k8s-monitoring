"""Sinh 2 dashboard Grafana dang ConfigMap (sidecar cua Grafana tu nap ConfigMap co nhan grafana_dashboard=1).
  - k8s-lab-overview : giam sat thoi gian thuc tu Prometheus (Node, Pod, restart, Disk/PVC, Network, canh bao)
  - k8s-lab-longterm : phan tich dai han tu ClickHouse (do phu du lieu, khoang trong, lich su canh bao, restart)
Chay:  python3 build_dashboards.py && kubectl --context kind-monitoring apply -f dashboards/k8s-lab-overview-configmap.json -f dashboards/k8s-lab-longterm-configmap.json -f dashboards/k8s-lab-anomaly-configmap.json
"""
import json
from pathlib import Path

OUT = Path(__file__).parent / "dashboards"
PROM = {"type": "prometheus", "uid": "prometheus"}
CH = {"type": "grafana-clickhouse-datasource", "uid": "${ch}"}


class Grid:
    def __init__(self):
        self.y = 0; self.x = 0; self.h = 0; self.panels = []; self.id = 0

    def row(self, title):
        self.newline(); self.id += 1
        self.panels.append({"type": "row", "title": title, "id": self.id, "collapsed": False,
                            "gridPos": {"x": 0, "y": self.y, "w": 24, "h": 1}, "panels": []})
        self.y += 1

    def newline(self):
        if self.x:
            self.y += self.h; self.x = 0; self.h = 0

    def add(self, p, w, h):
        if self.x + w > 24: self.newline()
        self.id += 1
        p["id"] = self.id; p["gridPos"] = {"x": self.x, "y": self.y, "w": w, "h": h}
        self.panels.append(p); self.x += w; self.h = max(self.h, h)


def prom(expr, legend="", instant=False, fmt=None, ref="A"):
    t = {"datasource": PROM, "expr": expr, "legendFormat": legend, "refId": ref}
    if instant: t.update(instant=True, range=False)
    if fmt: t["format"] = fmt
    return t


def ch(sql, fmt=1, ref="A"):  # fmt 0 = time series, 1 = table
    return {"datasource": CH, "editorType": "sql", "format": fmt, "queryType": "table" if fmt else "timeseries",
            "rawSql": sql, "refId": ref, "pluginVersion": "4.23.4"}


def thresholds(*steps):
    s = [{"color": "green", "value": None}] + [{"color": c, "value": v} for v, c in steps]
    return {"mode": "absolute", "steps": s}


def stat(title, targets, unit="none", th=None, desc="", decimals=None, color_mode="value"):
    d = {"unit": unit, "thresholds": th or thresholds(), "color": {"mode": "thresholds"}}
    if decimals is not None: d["decimals"] = decimals
    return {"type": "stat", "title": title, "description": desc, "targets": targets,
            "datasource": targets[0]["datasource"],
            "fieldConfig": {"defaults": d, "overrides": []},
            "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                        "colorMode": color_mode, "graphMode": "none", "textMode": "value_and_name",
                        "justifyMode": "center", "orientation": "horizontal"}}


def ts(title, targets, unit="none", stack=False, bars=False, desc="", max_=None, gap_ms=None, legend="table"):
    custom = {"lineWidth": 1, "fillOpacity": 70 if bars else 15, "showPoints": "never", "spanNulls": False,
              "drawStyle": "bars" if bars else "line", "stacking": {"mode": "normal" if stack else "none"}}
    if gap_ms: custom["insertNulls"] = gap_ms  # "Disconnect values": khong noi qua khoang trong du lieu
    d = {"unit": unit, "custom": custom, "color": {"mode": "palette-classic"}}
    if bars: d["min"] = 0
    if max_ is not None: d["max"] = max_; d["min"] = 0
    return {"type": "timeseries", "title": title, "description": desc, "targets": targets,
            "datasource": targets[0]["datasource"], "fieldConfig": {"defaults": d, "overrides": []},
            "options": {"legend": {"displayMode": legend, "placement": "right" if legend == "table" else "bottom",
                                   "calcs": ["lastNotNull", "max"] if legend == "table" else []},
                        "tooltip": {"mode": "multi", "sort": "desc"}}}


def table(title, targets, transformations=None, overrides=None, desc="", sort=None):
    return {"type": "table", "title": title, "description": desc, "targets": targets,
            "datasource": targets[0]["datasource"], "transformations": transformations or [],
            "fieldConfig": {"defaults": {"custom": {"align": "auto", "cellOptions": {"type": "auto"}}},
                            "overrides": overrides or []},
            "options": {"showHeader": True, "cellHeight": "sm", "sortBy": sort or [],
                        "footer": {"show": False}}}


def ov(name, **props):
    return {"matcher": {"id": "byName", "options": name},
            "properties": [{"id": k.replace("__", "."), "value": v} for k, v in props.items()]}


def color_bg(name, unit, th, decimals=None):
    props = [{"id": "unit", "value": unit}, {"id": "thresholds", "value": th},
             {"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "basic"}}]
    if decimals is not None: props.append({"id": "decimals", "value": decimals})
    return {"matcher": {"id": "byName", "options": name}, "properties": props}


def dashboard(uid, title, panels, templating, time_from, desc, refresh=""):
    return {"uid": uid, "title": title, "description": desc, "tags": ["k8s-lab"], "timezone": "browser",
            "schemaVersion": 41, "editable": True, "graphTooltip": 1, "refresh": refresh,
            "time": {"from": time_from, "to": "now"}, "templating": {"list": templating},
            "annotations": {"list": []}, "panels": panels}


NS = '$namespace'
# Rut gon ten PVC do operator sinh ra (vd prometheus-monitoring-kube-prometheus-prometheus-db-... -> prometheus-db)
SHORT_PVC = ('label_replace(label_replace(%s, "pvc", "$1", "persistentvolumeclaim", "(.*)"), '
             '"pvc", "$1-db", "persistentvolumeclaim", "(alertmanager|prometheus)-monitoring-kube-prometheus-.*")')

# ---------------------------------------------------------------- Overview (Prometheus)
g = Grid()
g.row("Tổng quan cụm")
g.add(stat("Node", [prom('sum(kube_node_status_condition{condition="Ready",status="true"})', "Ready", True),
                    prom("count(kube_node_info)", "Tổng", True, ref="B")],
           th=thresholds(), desc="Số node ở trạng thái Ready / tổng số node"), 4, 4)
g.add(stat("Pod", [prom(f'sum(kube_pod_status_phase{{phase="Running",namespace=~"{NS}"}})', "Running", True),
                   prom(f'count(kube_pod_info{{namespace=~"{NS}"}})', "Tổng", True, ref="B")]), 4, 4)
g.add(stat("Pod bất thường", [prom(f'sum(kube_pod_status_phase{{phase=~"Pending|Failed|Unknown",namespace=~"{NS}"}}) or vector(0)', "Pending/Failed/Unknown", True)],
           th=thresholds((1, "red")), color_mode="background"), 4, 4)
g.add(stat("Restart trong 1 giờ", [prom(f'round(sum(increase(kube_pod_container_status_restarts_total{{namespace=~"{NS}"}}[1h]))) or vector(0)', "container restart", True)],
           th=thresholds((1, "orange"), (5, "red")), color_mode="background"), 4, 4)
g.add(stat("Cảnh báo đang bật", [prom('count(ALERTS{alertstate="firing",alertname!~"Watchdog|InfoInhibitor"}) or vector(0)', "firing", True)],
           th=thresholds((1, "red")), color_mode="background"), 4, 4)
g.add(stat("PVC đầy nhất", [prom('max(max by (namespace,persistentvolumeclaim)(local_path_pvc_used_bytes) / on (namespace,persistentvolumeclaim) max by (namespace,persistentvolumeclaim)(kube_persistentvolumeclaim_resource_requests_storage_bytes))', "đã dùng", True)],
           unit="percentunit", th=thresholds((0.8, "orange"), (0.95, "red")), decimals=1, color_mode="background"), 4, 4)

g.row("Node")
node_tf = [{"id": "merge", "options": {}},
           {"id": "organize", "options": {"excludeByName": {"Time": True},
                                          "renameByName": {"node": "Node", "Value #A": "Ready", "Value #B": "CPU %",
                                                           "Value #C": "RAM %", "Value #D": "Ổ đĩa /var %",
                                                           "Value #E": "Số pod", "Value #F": "Pressure",
                                                           "Value #G": "Uptime"},
                                          "indexByName": {"node": 0, "Value #A": 1, "Value #F": 2, "Value #B": 3,
                                                          "Value #C": 4, "Value #D": 5, "Value #E": 6, "Value #G": 7}}}]
g.add(table("Trạng thái node", [
    prom('max by (node)(kube_node_status_condition{condition="Ready",status="true"})', instant=True, fmt="table", ref="A"),
    prom('100 * (1 - avg by (node)(rate(node_cpu_seconds_total{mode="idle",node!=""}[5m])))', instant=True, fmt="table", ref="B"),
    prom('100 * (1 - max by (node)(node_memory_MemAvailable_bytes{node!=""}) / max by (node)(node_memory_MemTotal_bytes{node!=""}))', instant=True, fmt="table", ref="C"),
    prom('100 * (1 - max by (node)(node_filesystem_avail_bytes{mountpoint="/var",node!=""}) / max by (node)(node_filesystem_size_bytes{mountpoint="/var",node!=""}))', instant=True, fmt="table", ref="D"),
    prom('count by (node)(kube_pod_info)', instant=True, fmt="table", ref="E"),
    prom('sum by (node)(kube_node_status_condition{condition=~"MemoryPressure|DiskPressure|PIDPressure",status="true"})', instant=True, fmt="table", ref="F"),
    prom('max by (node)(time() - node_boot_time_seconds{node!=""})', instant=True, fmt="table", ref="G"),
], node_tf, [
    {"matcher": {"id": "byName", "options": "Ready"}, "properties": [
        {"id": "mappings", "value": [{"type": "value", "options": {"1": {"text": "Ready", "color": "green"}, "0": {"text": "NotReady", "color": "red"}}}]},
        {"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "basic"}}]},
    {"matcher": {"id": "byName", "options": "Pressure"}, "properties": [
        {"id": "mappings", "value": [{"type": "value", "options": {"0": {"text": "Không", "color": "green"}}},
                                     {"type": "range", "options": {"from": 1, "to": 10, "result": {"text": "Có", "color": "red"}}}]},
        {"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "basic"}}]},
    color_bg("CPU %", "percent", thresholds((70, "orange"), (85, "red")), 1),
    color_bg("RAM %", "percent", thresholds((75, "orange"), (90, "red")), 1),
    color_bg("Ổ đĩa /var %", "percent", thresholds((75, "orange"), (85, "red")), 1),
    ov("Uptime", unit="s"),
], desc="Ready lấy từ kube-state-metrics; CPU/RAM/ổ đĩa lấy từ node-exporter. Trong kind, hai node dùng chung CPU, RAM và ổ đĩa của máy chủ WSL2."), 24, 5)
g.add(ts("CPU node (%)", [prom('100 * (1 - avg by (node)(rate(node_cpu_seconds_total{mode="idle",node!=""}[2m])))', "{{node}}")], "percent", max_=100, legend="list"), 8, 7)
g.add(ts("RAM node (%)", [prom('100 * (1 - max by (node)(node_memory_MemAvailable_bytes{node!=""}) / max by (node)(node_memory_MemTotal_bytes{node!=""}))', "{{node}}")], "percent", max_=100, legend="list"), 8, 7)
g.add(ts("Load average 1 phút", [prom('max by (node)(node_load1{node!=""})', "{{node}}")], "short", legend="list"), 8, 7)

g.row("Pod và restart")
g.add(ts("Pod theo trạng thái", [prom(f'sum by (phase)(kube_pod_status_phase{{namespace=~"{NS}"}}) > 0', "{{phase}}")], "short", stack=True, legend="list"), 8, 8)
g.add(ts("Restart container (mỗi 5 phút)", [prom(f'sum by (namespace,pod)(increase(kube_pod_container_status_restarts_total{{namespace=~"{NS}"}}[5m])) > 0', "{{namespace}}/{{pod}}")], "short", bars=True, legend="list",
         desc="Số lần container khởi động lại trong từng cửa sổ 5 phút"), 8, 8)
g.add(table("Container đang lỗi / chờ", [prom(f'max by (namespace,pod,container,reason)(kube_pod_container_status_waiting_reason{{namespace=~"{NS}"}}) == 1', instant=True, fmt="table")],
            [{"id": "organize", "options": {"excludeByName": {"Time": True, "Value": True}}}],
            desc="Container đang ở trạng thái Waiting kèm lý do (CrashLoopBackOff, ImagePullBackOff, ...)"), 8, 8)
g.add(table("Số lần restart trong khoảng thời gian đang xem", [prom(f'round(max by (namespace,pod,container)(increase(kube_pod_container_status_restarts_total{{namespace=~"{NS}"}}[$__range]))) > 0', instant=True, fmt="table")],
            [{"id": "organize", "options": {"excludeByName": {"Time": True}, "renameByName": {"Value": "Restart"}}}],
            [color_bg("Restart", "short", thresholds((5, "orange"), (20, "red")))],
            sort=[{"displayName": "Restart", "desc": True}]), 12, 8)
g.add(table("Container dừng do lỗi (lần gần nhất)", [prom(f'max by (namespace,pod,container,reason)(kube_pod_container_status_last_terminated_reason{{namespace=~"{NS}",reason=~"Error|OOMKilled|ContainerCannotRun|DeadlineExceeded|Evicted"}}) == 1', instant=True, fmt="table")],
            [{"id": "organize", "options": {"excludeByName": {"Time": True, "Value": True}}}],
            desc="Container có lần dừng gần nhất do lỗi (Error, OOMKilled, ...). Bỏ qua Completed/Unknown (do khởi động lại máy)."), 12, 8)
g.add(ts("CPU theo pod (core)", [prom(f'topk(10, sum by (namespace,pod)(rate(container_cpu_usage_seconds_total{{container!="",namespace=~"{NS}"}}[2m])))', "{{pod}}")], "short"), 12, 8)
g.add(ts("Bộ nhớ theo pod", [prom(f'topk(10, sum by (namespace,pod)(container_memory_working_set_bytes{{container!="",namespace=~"{NS}"}}))', "{{pod}}")], "bytes"), 12, 8)

g.row("Ổ đĩa và PVC")
g.add({"type": "bargauge", "title": "Dung lượng PVC đã dùng", "datasource": PROM,
       "description": "Đo bằng pvc-usage-exporter (du trên thư mục local-path) so với dung lượng PVC yêu cầu",
       "targets": [prom(SHORT_PVC % 'max by (namespace,persistentvolumeclaim)(local_path_pvc_used_bytes) / on (namespace,persistentvolumeclaim) max by (namespace,persistentvolumeclaim)(kube_persistentvolumeclaim_resource_requests_storage_bytes)',
                        "{{namespace}}/{{pvc}}", True)],
       "fieldConfig": {"defaults": {"unit": "percentunit", "min": 0, "max": 1, "decimals": 1,
                                    "thresholds": thresholds((0.8, "orange"), (0.95, "red")), "color": {"mode": "thresholds"}}, "overrides": []},
       "options": {"orientation": "horizontal", "displayMode": "gradient", "showUnfilled": True, "valueMode": "color",
                   "namePlacement": "top", "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}}}, 12, 8)
g.add(ts("PVC đã dùng (bytes)", [prom(SHORT_PVC % 'max by (namespace,persistentvolumeclaim)(local_path_pvc_used_bytes)', "{{pvc}}")], "bytes", legend="list"), 12, 8)
g.add(ts("Ổ đĩa node /var đã dùng (%)", [prom('100 * (1 - max by (node)(node_filesystem_avail_bytes{mountpoint="/var",node!=""}) / max by (node)(node_filesystem_size_bytes{mountpoint="/var",node!=""}))', "{{node}}")], "percent", legend="list", max_=100), 8, 7)
g.add(ts("Disk I/O node", [prom('sum by (node)(rate(node_disk_read_bytes_total{node!=""}[2m]))', "đọc {{node}}"),
                           prom('-sum by (node)(rate(node_disk_written_bytes_total{node!=""}[2m]))', "ghi {{node}}", ref="B")], "Bps", legend="list",
         desc="Giá trị âm là ghi, dương là đọc"), 8, 7)
g.add(ts("Ghi xuống đĩa theo pod", [prom(f'topk(8, sum by (pod)(rate(container_fs_writes_bytes_total{{container!="",namespace=~"{NS}"}}[2m])))', "{{pod}}")], "Bps", legend="list"), 8, 7)

g.row("Mạng")
g.add(ts("Lưu lượng mạng node (eth0)", [prom('sum by (node)(rate(node_network_receive_bytes_total{device="eth0",node!=""}[2m]))', "nhận {{node}}"),
                                         prom('-sum by (node)(rate(node_network_transmit_bytes_total{device="eth0",node!=""}[2m]))', "gửi {{node}}", ref="B")], "Bps", legend="list",
         desc="Giá trị âm là gửi, dương là nhận"), 8, 8)
g.add(ts("Lưu lượng mạng theo namespace", [prom(f'sum by (namespace)(rate(container_network_receive_bytes_total{{namespace=~"{NS}"}}[2m]))', "nhận {{namespace}}"),
                                            prom(f'-sum by (namespace)(rate(container_network_transmit_bytes_total{{namespace=~"{NS}"}}[2m]))', "gửi {{namespace}}", ref="B")], "Bps", legend="list"), 8, 8)
g.add(ts("Lỗi / drop gói tin", [prom('sum by (node)(rate(node_network_receive_errs_total{node!=""}[2m]) + rate(node_network_transmit_errs_total{node!=""}[2m]))', "lỗi {{node}}"),
                                 prom('sum by (node)(rate(node_network_receive_drop_total{node!=""}[2m]) + rate(node_network_transmit_drop_total{node!=""}[2m]))', "drop {{node}}", ref="B")], "pps", legend="list"), 8, 8)

g.row("Cảnh báo")
g.add(table("Cảnh báo đang hoạt động (Prometheus)", [prom('ALERTS{alertname!~"Watchdog|InfoInhibitor"}', instant=True, fmt="table")],
            [{"id": "filterFieldsByName", "options": {"include": {"names": ["alertname", "alertstate", "severity", "namespace", "pod", "node", "persistentvolumeclaim", "reason"]}}},
             {"id": "organize", "options": {"indexByName": {"alertname": 0, "alertstate": 1, "severity": 2, "namespace": 3, "pod": 4, "node": 5, "persistentvolumeclaim": 6, "reason": 7}}},
             {"id": "sortBy", "options": {"sort": [{"field": "alertstate"}]}}],
            [{"matcher": {"id": "byName", "options": "alertstate"}, "properties": [
                {"id": "mappings", "value": [{"type": "value", "options": {"firing": {"color": "red"}, "pending": {"color": "orange"}}}]},
                {"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "basic"}}]}],
            desc="pending = điều kiện đã đúng nhưng chưa đủ thời gian 'for'; firing = đã gửi sang Alertmanager"), 24, 10)

ns_var = {"name": "namespace", "label": "Namespace", "type": "query", "datasource": PROM,
          "query": {"query": "label_values(kube_pod_info, namespace)", "refId": "ns"}, "refresh": 2,
          "includeAll": True, "multi": True, "allValue": ".*", "current": {"text": "All", "value": "$__all"}}
overview = dashboard("k8s-lab-overview", "Kubernetes Lab — Tổng quan cụm", g.panels, [ns_var], "now-1h",
                     "Giám sát thời gian thực từ Prometheus: node, pod, restart, ổ đĩa/PVC, mạng, cảnh báo", "30s")

# ---------------------------------------------------------------- Anomaly (Prometheus + ClickHouse)
def zline(p, v=3):
    """Ve duong nguong |z| tren bieu do."""
    p["fieldConfig"]["defaults"]["thresholds"] = thresholds((v, "red"))
    p["fieldConfig"]["defaults"]["custom"]["thresholdsStyle"] = {"mode": "line+area"}
    return p


g = Grid()
g.row("Thời gian thực – z-score so với 1 giờ qua (Prometheus)")
g.add(zline(ts("|z| CPU container (top 8)", [prom('topk(8, abs(lab:container_cpu_cores:zscore))', "{{namespace}}/{{pod}}/{{container}}")], "short", legend="list",
               desc="z = (giá trị hiện tại − trung bình 1 giờ) / độ lệch chuẩn 1 giờ. Vùng đỏ: |z| > 3")), 12, 8)
g.add(zline(ts("|z| bộ nhớ container (top 8)", [prom('topk(8, abs(lab:container_memory_bytes:zscore))', "{{namespace}}/{{pod}}/{{container}}")], "short", legend="list")), 12, 8)
band = ts("CPU của $pod: giá trị hiện tại và dải bình thường (trung bình ± 3σ)", [
    prom('lab:container_cpu_cores:rate2m{namespace="$ns",pod="$pod"}', "hiện tại ({{container}})"),
    prom('lab:container_cpu_cores:avg1h{namespace="$ns",pod="$pod"}', "trung bình 1 giờ", ref="B"),
    prom('lab:container_cpu_cores:avg1h{namespace="$ns",pod="$pod"} + 3 * lab:container_cpu_cores:stddev1h{namespace="$ns",pod="$pod"}', "+3σ", ref="C"),
    prom('clamp_min(lab:container_cpu_cores:avg1h{namespace="$ns",pod="$pod"} - 3 * lab:container_cpu_cores:stddev1h{namespace="$ns",pod="$pod"}, 0)', "−3σ", ref="D")],
    "short", legend="list")
band["fieldConfig"]["overrides"] = [ov("+3σ", **{"custom__lineStyle": {"fill": "dash", "dash": [6, 4]}, "custom__fillOpacity": 0, "color": {"mode": "fixed", "fixedColor": "red"}}),
                                    ov("−3σ", **{"custom__lineStyle": {"fill": "dash", "dash": [6, 4]}, "custom__fillOpacity": 0, "color": {"mode": "fixed", "fixedColor": "red"}}),
                                    ov("trung bình 1 giờ", **{"custom__fillOpacity": 0, "color": {"mode": "fixed", "fixedColor": "green"}})]
g.add(band, 12, 8)
band2 = json.loads(json.dumps(band, ensure_ascii=False).replace("lab:container_cpu_cores:rate2m", "lab:container_memory_bytes")
                   .replace("lab:container_cpu_cores", "lab:container_memory_bytes").replace("CPU của", "Bộ nhớ của"))
band2["fieldConfig"]["defaults"]["unit"] = "bytes"
g.add(band2, 12, 8)
g.add(table("Cảnh báo bất thường đang hoạt động", [prom('ALERTS{detector!=""}', instant=True, fmt="table")],
            [{"id": "filterFieldsByName", "options": {"include": {"names": ["alertname", "alertstate", "detector", "namespace", "pod", "workload", "container", "metric"]}}}],
            [{"matcher": {"id": "byName", "options": "alertstate"}, "properties": [
                {"id": "mappings", "value": [{"type": "value", "options": {"firing": {"color": "red"}, "pending": {"color": "orange"}}}]},
                {"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "basic"}}]}]), 24, 6)

g.row("Dài hạn – so với 7 ngày qua (ClickHouse, robust z-score)")
g.add(table("Điểm bất thường hiện tại (cập nhật mỗi 5 phút)", [ch(
    "SELECT metric AS `Chỉ số`, namespace AS `Namespace`, workload AS `Workload`, container AS `Container`,\n"
    "       if(metric = 'memory', current / 1048576, current) AS `Hiện tại`, if(metric = 'memory', baseline_median / 1048576, baseline_median) AS `Trung vị 7 ngày`,\n"
    "       round(zscore, 1) AS `z`, baseline_points AS `Số khung nền`\n"
    "FROM observability.anomaly_scores ORDER BY zscore DESC LIMIT 15")],
    [], [color_bg("z", "short", thresholds((3.5, "orange"), (5, "red")), 1), ov("Hiện tại", decimals=3), ov("Trung vị 7 ngày", decimals=3)],
    desc="Bộ nhớ tính bằng MiB, CPU tính bằng core. robust z = 0,6745 × (hiện tại − trung vị) / MAD; cảnh báo khi z > 5 trong 5 phút."), 24, 8)
g.add(ts("$wl: CPU theo khung 5 phút so với trung vị 7 ngày", [ch(
    "SELECT bucket AS time, greatest(max_value - min_value, 0) / 300 AS `CPU (core)`\nFROM observability.metric_rollup_5m_view\n"
    "WHERE metric_name = 'container_cpu_usage_seconds_total' AND tags['namespace'] = '$ns' AND startsWith(tags['pod'], '$wl')\n"
    "  AND tags['container'] NOT IN ('', 'POD') AND bucket >= toDateTime($__fromTime) AND bucket <= toDateTime($__toTime) ORDER BY time", fmt=0),
    ch("SELECT t AS time, med AS `Trung vị 7 ngày` FROM (SELECT any(baseline_median) AS med FROM observability.anomaly_scores WHERE metric = 'cpu' AND namespace = '$ns' AND workload = '$wl')\n"
       "ARRAY JOIN [toDateTime($__fromTime), toDateTime($__toTime)] AS t ORDER BY t", fmt=0, ref="B")],
    "short", legend="list", gap_ms=600000), 24, 8)
g.add(table("Lịch sử bất thường dài hạn (z > 5)", [ch(
    "SELECT min(computed_at) AS `Bắt đầu`, max(computed_at) AS `Lần cuối`, metric AS `Chỉ số`, namespace AS `Namespace`, workload AS `Workload`, container AS `Container`,\n"
    "       round(max(zscore), 1) AS `z lớn nhất`, count() AS `Số lần (5 phút)`\n"
    "FROM observability.anomaly_history WHERE $__timeFilter(computed_at)\n"
    "GROUP BY metric, namespace, workload, container, toStartOfHour(computed_at) ORDER BY `Bắt đầu` DESC LIMIT 100")], []), 24, 7)

an_vars = [
    {"name": "ns", "label": "Namespace", "type": "custom", "query": "demo,monitoring,kube-system", "current": {"text": "demo", "value": "demo"}},
    {"name": "pod", "label": "Pod", "type": "query", "datasource": PROM, "refresh": 2,
     "query": {"query": 'label_values(lab:container_cpu_cores:rate2m{namespace="$ns"}, pod)', "refId": "pod"}},
    {"name": "wl", "label": "Workload", "type": "custom", "query": "demo-api,clickhouse-0,monitoring-grafana", "current": {"text": "demo-api", "value": "demo-api"}},
    {"name": "ch", "label": "ClickHouse", "type": "datasource", "query": "grafana-clickhouse-datasource", "current": {}, "hide": 2, "refresh": 1},
]
anomaly = dashboard("k8s-lab-anomaly", "Kubernetes Lab — Phát hiện bất thường", g.panels, an_vars, "now-3h",
                    "Hai bộ phát hiện: z-score 1 giờ (Prometheus, thời gian thực) và robust z-score 7 ngày (ClickHouse)", "30s")

# ---------------------------------------------------------------- Long-term (ClickHouse)
g = Grid()
g.row("Kho dữ liệu dài hạn")
g.add(stat("Mẫu đã lưu (thô)", [ch("SELECT count() AS samples FROM observability.`.inner_id.samples.0da4deb3-57f6-4edb-8852-e02078572ea9`")], "short"), 4, 4)
g.add(stat("Dung lượng trên đĩa", [ch("SELECT sum(bytes_on_disk) AS bytes FROM system.parts WHERE database='observability' AND active")], "bytes"), 4, 4)
g.add(stat("Số chuỗi (series)", [ch("SELECT uniqExact(id) AS series FROM observability.`.inner_id.tags.0da4deb3-57f6-4edb-8852-e02078572ea9`")], "short"), 4, 4)
g.add(stat("Dữ liệu từ ngày", [ch("SELECT toUnixTimestamp(min(bucket))*1000 AS first FROM observability.metric_rollup_5m")], "time:DD/MM/YYYY HH:mm"), 4, 4)
g.add(stat("Độ trễ ghi hiện tại", [ch("SELECT dateDiff('second', max(timestamp), now64(3)) AS lag FROM observability.metric_samples WHERE metric_name='up' AND timestamp > now() - INTERVAL 1 DAY")],
           "s", th=thresholds((60, "orange"), (300, "red")), color_mode="background"), 4, 4)
g.add(stat("Cảnh báo đã lưu", [ch("SELECT count() AS alerts FROM observability.alert_events WHERE status='firing' AND alertname != 'PipelineSelfTest'")], "short"), 4, 4)

g.row("Độ phủ dữ liệu và khoảng trống")
g.add(ts("Số mẫu 'up' nhận được mỗi 5 phút", [ch(
    "SELECT bucket AS time, sum(samples) AS samples\nFROM observability.metric_rollup_5m_view\n"
    "WHERE metric_name = 'up' AND bucket >= toDateTime($__fromTime) AND bucket <= toDateTime($__toTime)\nGROUP BY time ORDER BY time", fmt=0)],
    "short", bars=True, legend="hidden", gap_ms=600000,
    desc="Khi hệ thống chạy, mỗi 5 phút ClickHouse nhận đều khoảng 200 mẫu 'up'. Khoảng không có cột = không có dữ liệu (Prometheus không scrape được, thường do máy tắt hoặc ngủ)."), 24, 7)
g.add(table("Các khoảng trống dữ liệu > 5 phút", [ch(
    "SELECT prev_ts AS `Bắt đầu`, ts AS `Kết thúc`, round(dateDiff('second', prev_ts, ts)/60, 1) AS `Phút`\n"
    "FROM (\n  SELECT ts, lagInFrame(ts) OVER (ORDER BY ts ROWS BETWEEN 1 PRECEDING AND CURRENT ROW) AS prev_ts\n"
    "  FROM (SELECT DISTINCT toDateTime(timestamp) AS ts FROM observability.metric_samples\n"
    "        WHERE metric_name = 'up' AND $__timeFilter(timestamp))\n)\n"
    "WHERE prev_ts > toDateTime(0) AND dateDiff('second', prev_ts, ts) > 300\nORDER BY `Bắt đầu` DESC")],
    [], [ov("Phút", unit="m")],
    desc="Phát hiện tự động bằng SQL: hai lần scrape liên tiếp cách nhau quá 5 phút. Đối chiếu với nhật ký Sleep/Shutdown của Windows trong báo cáo."), 10, 9)
g.add(ts("Bộ nhớ container namespace monitoring (gộp 5 phút)", [ch(
    "SELECT bucket AS time, concat(tags['pod'], ' / ', tags['container']) AS series, avg_value / 1048576 AS memory_mib\n"
    "FROM observability.metric_rollup_5m_view\nWHERE metric_name = 'container_memory_working_set_bytes' AND tags['namespace'] = 'monitoring'\n"
    "  AND tags['container'] NOT IN ('', 'POD') AND bucket >= toDateTime($__fromTime) AND bucket <= toDateTime($__toTime)\nORDER BY time", fmt=0)],
    "decmbytes", gap_ms=600000, legend="hidden",
    desc="Dùng bảng gộp 5 phút. Khoảng không có dữ liệu được để trống (không nối thẳng)."), 14, 9)

g.row("Sự cố và cảnh báo (lưu dài hạn)")
g.add(table("Lịch sử cảnh báo (Alertmanager → ClickHouse)", [ch(
    "SELECT min(starts_at) AS `Bắt đầu`, maxIf(ends_at, status = 'resolved') AS `Kết thúc`,\n"
    "       alertname AS `Cảnh báo`, severity AS `Mức`, namespace AS `Namespace`,\n"
    "       multiIf(node != '', node, any(labels)['persistentvolumeclaim'] != '', any(labels)['persistentvolumeclaim'],\n"
    "               any(labels)['statefulset'] != '', any(labels)['statefulset'], pod) AS `Đối tượng`,\n"
    "       dateDiff('second', min(starts_at), maxIf(ends_at, status = 'resolved')) AS `Thời lượng`,\n"
    "       argMax(summary, received_at) AS `Nội dung`\n"
    "FROM observability.alert_events\nWHERE $__timeFilter(received_at) AND alertname != 'PipelineSelfTest'\n"
    "GROUP BY fingerprint, alertname, severity, namespace, pod, node, starts_at\nORDER BY `Bắt đầu` DESC LIMIT 200")],
    [], [ov("Thời lượng", unit="s"),
         {"matcher": {"id": "byName", "options": "Mức"}, "properties": [
             {"id": "mappings", "value": [{"type": "value", "options": {"critical": {"color": "red"}, "warning": {"color": "orange"}}}]},
             {"id": "custom.cellOptions", "value": {"type": "color-text"}}]},
         ov("Nội dung", **{"custom__width": 420})],
    desc="Mỗi dòng là một sự cố: thời điểm bắt đầu firing, thời điểm resolved và thời lượng."), 24, 13)
g.add(ts("Số lần restart container theo giờ (ClickHouse)", [ch(
    "SELECT toStartOfHour(bucket) AS time, tags['namespace'] AS series, sum(d) AS restarts FROM (\n"
    "  SELECT bucket, tags, greatest(max_value - min_value, 0) AS d FROM observability.metric_rollup_5m_view\n"
    "  WHERE metric_name = 'kube_pod_container_status_restarts_total' AND bucket >= toDateTime($__fromTime) AND bucket <= toDateTime($__toTime))\n"
    "GROUP BY time, series HAVING restarts > 0 ORDER BY time", fmt=0)], "short", bars=True, legend="list", stack=True, max_=None,
    desc="Tính từ bộ đếm restart trong bảng gộp 5 phút"), 12, 8)
g.add(ts("Số cảnh báo firing theo giờ", [ch(
    "SELECT toStartOfHour(received_at) AS time, severity AS series, count() AS alerts FROM observability.alert_events\n"
    "WHERE status = 'firing' AND alertname != 'PipelineSelfTest' AND $__timeFilter(received_at) GROUP BY time, series ORDER BY time", fmt=0)],
    "short", bars=True, legend="list", stack=True), 12, 8)

ch_var = {"name": "ch", "label": "ClickHouse", "type": "datasource", "query": "grafana-clickhouse-datasource",
          "current": {}, "hide": 2, "refresh": 1}
longterm = dashboard("k8s-lab-longterm", "Kubernetes Lab — Lưu trữ dài hạn (ClickHouse)", g.panels, [ch_var], "now-7d",
                     "Phân tích dài hạn từ ClickHouse: độ phủ dữ liệu, khoảng trống, lịch sử cảnh báo, restart")

OUT.mkdir(exist_ok=True)
for d in (overview, anomaly, longterm):
    body = json.dumps(d, ensure_ascii=False, indent=1)
    (OUT / f"{d['uid']}.json").write_text(body, encoding="utf-8")
    cm = {"apiVersion": "v1", "kind": "ConfigMap",
          "metadata": {"name": f"dashboard-{d['uid']}", "namespace": "monitoring", "labels": {"grafana_dashboard": "1"}},
          "data": {f"{d['uid']}.json": body}}
    (OUT / f"{d['uid']}-configmap.json").write_text(json.dumps(cm, ensure_ascii=False, indent=1), encoding="utf-8")
    print("wrote", d["uid"], len(d["panels"]), "panels")
