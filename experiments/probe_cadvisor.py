"""Poll the same cAdvisor series through the API server, saving only the relevant sample."""
import json
import subprocess
import time
from pathlib import Path

command = ["kubectl", "--context", "kind-monitoring", "get", "--raw",
           "/api/v1/nodes/monitoring-worker/proxy/metrics/cadvisor"]
rows = []
start = time.monotonic()
for index in range(6):
    time.sleep(max(0, start + 10 * index - time.monotonic()))
    body = subprocess.check_output(command, text=True)
    matches = [line for line in body.splitlines()
               if line.startswith("container_memory_working_set_bytes{")
               and 'container="prometheus"' in line
               and 'namespace="monitoring"' in line
               and 'pod="prometheus-monitoring-kube-prometheus-prometheus-0"' in line]
    rows.append({"observed_epoch": time.time(), "samples": matches})
    print([line.rsplit("}", 1)[-1] for line in matches], flush=True)
out = Path("results/t1") / f"cadvisor-probe-{int(rows[0]['observed_epoch'])}.json"
out.write_text(json.dumps(rows, indent=2))
print(out)
