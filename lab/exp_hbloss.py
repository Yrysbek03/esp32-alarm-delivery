"""Тәжірибе 3: heartbeat жоғалғанда орталықтың жалған «байланыс үзілді» шешімі.

Хостта іске қосылады (брокер Docker-де, localhost:1883; орталықтың базасы lab/lab.db).
Түйін әр heartbeat-ті p ықтималдықпен әдейі жібермейді (cfg hbloss, промилле), бірақ
нөмірін (seq) бәрібір арттырады. Сондықтан келген heartbeat-тердің seq арасынан
қатарынан неше heartbeat (m) жоғалғаны белгілі болады.
Әр аралық үшін орталықтың links кестесінен k = 2 ('down', detail 'hb ...') және
k = 3 ('down_k3') шешімі шыққан-шықпағаны тексеріледі.
Нәтиже: results/hbloss_gaps.csv (әр аралық бір жол), экранға P(шешім | m).

Қолданылуы:
  .venv/bin/python lab/exp_hbloss.py --hb 5 --loss 200 --minutes 45
"""
import argparse
import csv
import json
import os
import sqlite3
import threading
import time
from collections import defaultdict

import paho.mqtt.client as mqtt

p = argparse.ArgumentParser()
p.add_argument("--node", default="esp32-1")
p.add_argument("--hb", type=int, default=5, help="heartbeat аралығы, с")
p.add_argument("--loss", type=int, default=200, help="жоғалту ықтималдығы, промилле")
p.add_argument("--minutes", type=float, default=45)
p.add_argument("--db", default="lab/lab.db")
p.add_argument("--out", default="lab/results/hbloss_gaps.csv")
a = p.parse_args()

N = a.node
lock = threading.Lock()
hbs = []          # (t, seq)
cfgok = [None]


def on_msg(c, u, m):
    now = time.time()
    kind = m.topic.split("/")[-1]
    try:
        d = json.loads(m.payload.decode() or "{}")
    except ValueError:
        return
    with lock:
        if kind == "hb":
            hbs.append((now, d.get("seq")))
        elif kind == "cfgok":
            cfgok[0] = d


def send_cfg(d):
    cfgok[0] = None
    cl.publish(f"site/{N}/cfg", json.dumps(d), qos=1)
    t0 = time.time()
    while cfgok[0] is None and time.time() - t0 < 10:
        time.sleep(0.1)
    return cfgok[0]


cl = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="exp-hbloss")
cl.on_message = on_msg
cl.connect("localhost", 1883, keepalive=30)
cl.subscribe(f"site/{N}/#", qos=1)
cl.loop_start()

ok = send_cfg({"hb": a.hb * 1000, "hbloss": a.loss, "armed": 0, "clean": 1})
if not ok:
    raise SystemExit("cfg жауабы жоқ")
print(f"басталды: H = {a.hb} с, p = {a.loss / 10:.1f} %, {a.minutes} мин", flush=True)
t_start = time.time()
time.sleep(a.minutes * 60)
send_cfg({"hbloss": 0})
time.sleep(3 * a.hb + 2)        # соңғы аралықтың шешімі тіркелсін
t_end = time.time()

with lock:
    seq = [(t, s) for t, s in hbs if t >= t_start + 2 * a.hb]   # басындағы өтпелі кезеңсіз
db = sqlite3.connect(a.db)
ev = db.execute("SELECT event, t FROM links WHERE obj=? AND t BETWEEN ? AND ? "
                "AND (event='down_k3' OR (event='down' AND detail LIKE 'hb %'))",
                (N, t_start, t_end)).fetchall()
db.close()

rows = []
for (t0, s0), (t1, s1) in zip(seq, seq[1:]):
    if s0 is None or s1 is None:
        continue
    m = s1 - s0 - 1                         # қатарынан жоғалған heartbeat саны
    k2 = any(e == "down" and t0 < t <= t1 for e, t in ev)
    k3 = any(e == "down_k3" and t0 < t <= t1 for e, t in ev)
    rows.append([f"{t0:.3f}", f"{t1:.3f}", m, f"{t1 - t0:.3f}", int(k2), int(k3)])

os.makedirs(os.path.dirname(a.out), exist_ok=True)
with open(a.out, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["t_prev", "t_next", "missed", "gap_s", "k2_fired", "k3_fired"])
    w.writerows(rows)

stat = defaultdict(lambda: [0, 0, 0])
for r in rows:
    st = stat[r[2]]
    st[0] += 1; st[1] += r[4]; st[2] += r[5]
sent = sum(r[2] + 1 for r in rows)
lost = sum(r[2] for r in rows)
print(f"heartbeat: {sent}, жоғалды {lost} ({100 * lost / max(sent, 1):.1f} %)")
print("m  аралық  k=2 шешім  k=3 шешім")
for m in sorted(stat):
    n, f2, f3 = stat[m]
    print(f"{m}  {n:6d}  {f2:4d} ({100 * f2 / n:5.1f} %)  {f3:4d} ({100 * f3 / n:5.1f} %)")
print("БІТТІ", flush=True)
