"""Export dashboard ClickHouse tu Grafana va (neu can) chuyen query sang metric_samples_unique.
Dung: GF_URL=http://127.0.0.1:13000 GF_USER=... GF_PASS=... python3 grafana_dashboard.py OUT_DIR [--apply]"""
import base64, json, os, re, sys, urllib.request
from pathlib import Path

url, user, pw = os.environ["GF_URL"], os.environ["GF_USER"], os.environ["GF_PASS"]
out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
apply = "--apply" in sys.argv
auth = "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()

def call(path, body=None):
    req = urllib.request.Request(url + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": auth, "Content-Type": "application/json"},
                                 method="GET" if body is None else "POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())

health = call("/api/health"); print("grafana", health.get("version"))
dss = call("/api/datasources")
(out / "datasources.json").write_text(json.dumps(
    [{k: d.get(k) for k in ("name", "type", "uid", "url", "jsonData")} for d in dss], indent=2))
print("datasources:", [(d["name"], d["type"]) for d in dss])
found = call("/api/search?type=dash-db")
(out / "dashboards_list.json").write_text(json.dumps(found, indent=2, ensure_ascii=False))
pat = re.compile(r"observability\.metric_samples(?!_unique)\b")
for item in found:
    full = call(f"/api/dashboards/uid/{item['uid']}")
    text = json.dumps(full["dashboard"], ensure_ascii=False)
    if "observability." not in text:
        continue
    safe = re.sub(r"[^A-Za-z0-9]+", "_", item["title"]).strip("_")
    (out / f"dashboard_{safe}_before.json").write_text(json.dumps(full["dashboard"], indent=2, ensure_ascii=False))
    n_raw = len(pat.findall(text)); n_uni = text.count("metric_samples_unique")
    panels = [(p.get("title"), p.get("type")) for p in full["dashboard"].get("panels", [])]
    print(f"dashboard '{item['title']}' uid={item['uid']} panels={panels} raw_refs={n_raw} unique_refs={n_uni}")
    if n_raw and apply:
        new = json.loads(pat.sub("observability.metric_samples_unique", text))
        res = call("/api/dashboards/db", {"dashboard": new, "folderUid": full["meta"].get("folderUid", ""),
                                          "overwrite": True, "message": "Chuyen query sang metric_samples_unique (khu trung lap)"})
        print("updated:", res.get("status"), "version", res.get("version"))
        after = call(f"/api/dashboards/uid/{item['uid']}")["dashboard"]
        (out / f"dashboard_{safe}_after.json").write_text(json.dumps(after, indent=2, ensure_ascii=False))
        t2 = json.dumps(after, ensure_ascii=False)
        print("after: raw_refs", len(pat.findall(t2)), "unique_refs", t2.count("metric_samples_unique"))
