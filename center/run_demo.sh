#!/bin/zsh
# Демоны іске қосу: брокер, бақылау орталығы және екі имитатор.
# Тоқтату: Ctrl+C
cd "$(dirname "$0")"
PY=.venv/bin/python
mosquitto -p 1883 > /dev/null 2>&1 & MQ=$!
sleep 1
$PY -I center.py --db demo.db & C=$!
sleep 1
$PY -I simulator.py --objects 2 & S1=$!
$PY -I simulator.py --objects 1 --name nysan-3 --drop-after 25 & S2=$!
sleep 1
open http://localhost:8080
trap "kill $S1 $S2 $C $MQ 2>/dev/null; exit" INT TERM
wait
