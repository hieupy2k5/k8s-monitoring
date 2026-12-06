#!/usr/bin/env bash
# T1 lap lai: 3 cua so 60 phut day du du lieu (toan bo series) + 1 series memory 10 phut.
set -u; cd "$(dirname "$0")/.."
OUT=results/t1-repeat; mkdir -p $OUT
for END in 1794456000 1794477600 1794481200; do   # 2026-11-12T04:00Z, 2026-11-12T10:00Z, 2026-11-12T11:00Z
  python3 experiments/compare_all.py $END 3600 "$OUT/all-60m-$(date -u -d @$END +%Y%m%dT%H%MZ)" | sed -n '/totals/,/passed/p' | tr -d '\n '; echo
  timeout 300 python3 experiments/compare_memory.py $END --unique | grep -E '"(source_samples|matched|missing_timestamps|passed)"' | tr -d '\n '; echo
done
