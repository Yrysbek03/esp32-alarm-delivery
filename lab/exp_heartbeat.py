"""Тәжірибе 2: түйіннің кенет істен шығуын анықтау уақыты.

Хостта (Mac) іске қосылады: ESP32 USB арқылы қосулы, брокер Docker-де (localhost:1883).
Істен шығу: USB-UART RTS сигналы ESP32-нің EN пинін төмен ұстайды (reset күйі),
бұл қоректің кенет өшуіне тең: түйін ешнәрсе жібере алмайды.

Әр жүгіріс:
  1) ESP32-ге heartbeat аралығы H жіберіледі, бірнеше heartbeat келгенше күтеміз.
  2) Кездейсоқ сәтте (heartbeat фазасына тәуелсіз) ESP32 reset күйінде ұсталады: t_fail.
  3) Жазылады: соңғы heartbeat уақыты, MQTT Last Will (status offline) келген уақыт.
  4) Heartbeat бойынша анықтау: орталық соңғы heartbeat-тен кейін k*H өтсе үзілді дейді
     (watchdog қадамы 0,5 с), яғни t_det = t_last_hb + k*H (+ ≤ 0,5 с).
  5) ESP32 босатылады, қайта қосылғанша күтеміз (қалпына келу уақыты да жазылады).
Нәтиже: results/heartbeat.csv

Қолданылуы:
  .venv/bin/python lab/exp_heartbeat.py --hb 5 10 30 --reps 5
"""
import argparse
import csv
import json
import os
import random
import sqlite3
import threading
import time

import paho.mqtt.client as mqtt
import serial

p = argparse.ArgumentParser()
p.add_argument("--node", default="esp32-1")
p.add_argument("--port", default="/dev/cu.usbserial-0001")
p.add_argument("--hb", type=int, nargs="+", default=[5, 10, 30])
p.add_argument("--k", type=int, nargs="+", default=[2, 3])
p.add_argument("--reps", type=int, default=5)
p.add_argument("--out", default="lab/results/heartbeat.csv")
p.add_argument("--db", default="lab/lab.db", help="орталықтың базасы (контейнермен ортақ папка)")
a = p.parse_args()

N = a.node
lock = threading.Lock()
hb_times = []
status = []      # (t, state)
cfgok = [None]


def on_msg(c, u, m):
    now = time.time()
    kind = m.topic.split("/")[-1]
    try:
        d = json.loads(m.payload.decode() or "{}")
    except ValueError:
        d = {}
    with lock:
        if kind == "hb":
            hb_times.append(now)
        elif kind == "status" and not m.retain:
            status.append((now, d.get("state")))
        elif kind == "cfgok":
            cfgok[0] = d


cl = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="exp-hb")
cl.on_message = on_msg
cl.connect("localhost", 1883, keepalive=30)
cl.subscribe(f"site/{N}/#", qos=1)
cl.loop_start()

ser = serial.Serial()
ser.port = a.port
ser.baudrate = 115200
ser.dtr = False
ser.rts = False
ser.open()


def hold_reset(on):
    ser.dtr = False
    ser.rts = on   # RTS = 1 -> EN = 0 (reset күйі)


def wait_hbs(n, timeout):
    t0 = time.time()
    with lock:
        start = len(hb_times)
    while time.time() - t0 < timeout:
        with lock:
            if len(hb_times) - start >= n:
                return True
        time.sleep(0.2)
    return False


def send_cfg(d):
    cfgok[0] = None
    cl.publish(f"site/{N}/cfg", json.dumps(d), qos=1)
    t0 = time.time()
    while cfgok[0] is None and time.time() - t0 < 10:
        time.sleep(0.1)
    return cfgok[0]


os.makedirs(os.path.dirname(a.out), exist_ok=True)
new = not os.path.exists(a.out)
f = open(a.out, "a", newline="")
w = csv.writer(f)
if new:
    w.writerow(["t_fail", "hb_s", "rep", "last_hb_before_fail_s", "lwt_after_fail_s",
                "det_k2_after_fail_s", "det_k3_after_fail_s", "recover_s",
                "center_k2_after_fail_s", "center_k3_after_fail_s"])

hold_reset(False)
plan = [(H, r) for r in range(1, a.reps + 1) for H in a.hb]
random.seed(1)
print(f"{len(plan)} жүгіріс", flush=True)
for H, rep in plan:
    if not wait_hbs(1, 60):
        print("heartbeat жоқ, тоқтаймын", flush=True)
        break
    if not send_cfg({"hb": H * 1000, "armed": 0}):
        print("cfg жауабы жоқ", flush=True)
        continue
    wait_hbs(2, 3 * H + 10)
    time.sleep(random.uniform(0, H))          # істен шығу сәті heartbeat фазасына тәуелсіз
    with lock:
        status.clear()
    t_fail = time.time()
    hold_reset(True)
    wait_s = max(3 * H, 15) + 15
    time.sleep(wait_s)
    with lock:
        last = max([t for t in hb_times if t <= t_fail + 0.05], default=None)
        lwt = next((t for t, s in status if s == "offline" and t >= t_fail), None)
    t_rel = time.time()
    hold_reset(False)
    with lock:
        n0 = len(hb_times)
    rec = None
    t0 = time.time()
    while time.time() - t0 < 90:
        with lock:
            if len(hb_times) > n0:
                rec = hb_times[n0] - t_rel
                break
        time.sleep(0.2)
    # орталықтың өзі тіркеген анықтау сәті (links кестесі)
    cdb = sqlite3.connect(a.db)
    def first(ev):
        # тек heartbeat жазбалары (detail 'hb ...'); LWT жазбасы да event='down', оны алмаймыз
        r = cdb.execute("SELECT min(t) FROM links WHERE obj=? AND event=? AND detail LIKE 'hb %' AND t>=?", (N, ev, t_fail)).fetchone()[0]
        return f"{r - t_fail:.3f}" if r else ""
    c2, c3 = first("down"), first("down_k3")
    cdb.close()
    lb = (t_fail - last) if last else None
    det2 = (last + 2 * H - t_fail) if last else None
    det3 = (last + 3 * H - t_fail) if last else None
    lw = (lwt - t_fail) if lwt else None
    w.writerow([f"{t_fail:.3f}", H, rep, f"{lb:.3f}" if lb is not None else "", f"{lw:.3f}" if lw is not None else "",
                f"{det2:.3f}" if det2 is not None else "", f"{det3:.3f}" if det3 is not None else "",
                f"{rec:.3f}" if rec is not None else "", c2, c3])
    f.flush()
    print(f"{time.strftime('%H:%M:%S')} H={H}s rep={rep}: k2 {det2:.1f} с, k3 {det3:.1f} с, LWT {lw if lw is None else round(lw,1)} с, орталық k2 {c2} k3 {c3}, қалпына келу {rec if rec is None else round(rec,1)} с", flush=True)
    time.sleep(2)

send_cfg({"hb": 5000, "armed": 1})
f.close()
ser.close()
print("БІТТІ", flush=True)
