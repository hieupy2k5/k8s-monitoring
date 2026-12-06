# Ham dung chung cho cac script kiem thu. Dung: source experiments/lib.sh
K="kubectl --context kind-monitoring -n monitoring"
PROM_POD=prometheus-monitoring-kube-prometheus-prometheus-0
AM_POD=alertmanager-monitoring-kube-prometheus-alertmanager-0
urlenc(){ python3 -c 'import sys,urllib.parse;print(urllib.parse.urlencode(dict(zip(sys.argv[1::2],sys.argv[2::2]))))' "$@"; }
# Truy van Prometheus qua pod proxy cua API server (khong can port-forward, khong phu thuoc Service)
promq(){ $K get --raw "/api/v1/namespaces/monitoring/pods/$PROM_POD:9090/proxy/api/v1/query?$(urlenc query "$1")"; }
promget(){ $K get --raw "/api/v1/namespaces/monitoring/pods/$PROM_POD:9090/proxy$1"; }
amget(){ $K get --raw "/api/v1/namespaces/monitoring/pods/$AM_POD:9093/proxy$1"; }
# promv 'expr' -> in "labels value" moi dong
promv(){ promq "$1" | python3 -c '
import sys,json
d=json.load(sys.stdin)["data"]["result"]
for r in d:
    m=r["metric"]; print(" ".join(f"{k}={v}" for k,v in sorted(m.items()) if k!="__name__") or "-", r["value"][1])'; }
chq(){ $K exec -i clickhouse-0 -- sh -c 'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --multiquery --format "'"${1:-PrettyCompactMonoBlock}"'"'; }
now(){ date -u +%FT%TZ; }
