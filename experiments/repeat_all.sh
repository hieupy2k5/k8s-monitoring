#!/usr/bin/env bash
# Lap lai T6 (8 kich ban su co) va T8 (phat hien bat thuong) nhieu lan de tinh trung binh / do lech.
# Chay trong WSL: bash experiments/repeat_all.sh [so_lan]   (mac dinh 3; moi vong ~1h40)
set -u
cd "$(dirname "$0")"
N=${1:-3}
LOG=../results/repeat_$(date -u +%Y%m%dT%H%M%SZ).log
say(){ echo "[$(date -u +%FT%TZ)] $*" | tee -a "$LOG"; }
pysleep(){ python3 -c "import time; time.sleep($1)"; }
for i in $(seq 1 "$N"); do
  say "=== vong $i/$N: T6 (S1-S8)"
  python3 -u t6_chaos.py pod clickhouse node 2>&1 | grep -v memcache | grep -E "RESULT_DIR|Traceback|Error" | tee -a "$LOG"
  say "vong $i: cho cum on dinh 5 phut, khoi dong lai demo-api lam du lieu nen moi"
  pysleep 300
  kubectl --context kind-monitoring -n demo rollout restart deploy/demo-api >/dev/null
  kubectl --context kind-monitoring -n demo rollout status deploy/demo-api --timeout=180s >/dev/null
  say "vong $i: cho 32 phut de bo z-score 1 gio co du lieu nen"
  pysleep 1920
  say "vong $i: T8"
  python3 -u t8_anomaly.py --quiet-hours 0.5 2>&1 | grep -v memcache | grep -E "RESULT_DIR|false positives|Traceback|Error" | tee -a "$LOG"
done
say "XONG $N vong"
