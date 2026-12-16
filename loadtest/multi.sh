#!/bin/sh
# Генератор в P процессах: multi.sh <всего пользователей> <процессов> <папка итогов>
N=$1; P=$2; OUT=$3; per=$((N / P)); mkdir -p "$OUT"
ulimit -n 20000
for k in $(seq 0 $((P - 1))); do
  ds=0; [ "$k" = 0 ] && ds=1
  OFFSET=$((k * per)) DOCKER_STATS=$ds backend/.venv/bin/python loadtest/run.py http://127.0.0.1:18000 $per "$OUT/p$k.json" >/dev/null 2>&1 &
done
wait
