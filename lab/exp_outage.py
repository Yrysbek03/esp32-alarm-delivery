"""Тәжірибе 1: байланыс үзілісі кезінде дабылдың жетуі.

Контейнер ішінде іске қосылады (брокермен бір хостта, lo арқылы).
Үзіліс: eth0-дағы MQTT трафигі iptables DROP арқылы D секундқа тоқтатылады
(тек ESP32 трафигі; орталық пен осы скрипт lo арқылы жұмыс істейді).

Әр жүгіріс:
  1) ESP32-ге режим жіберіледі: sf=1 (кезек + орталықтың ACK-і, QoS 1) немесе sf=0 (QoS 0, бір рет).
  2) ESP32 әр GAP мс сайын сынақ дабылын шығарады: үзілістен PRE с бұрын басталып, POST с кейін бітеді.
  3) PRE с кейін үзіліс D с.
  4) Барлық дабыл жеткенше не DRAIN с өткенше күтеміз.
Нәтиже: results/outage.csv (әр дабыл бір жол).

Қолданылуы (контейнер ішінде):
  python /work/lab/exp_outage.py --durations 10 30 60 --reps 3
"""
import argparse
import csv
import json
import os
import subprocess
import threading
import time

import paho.mqtt.client as mqtt

p = argparse.ArgumentParser()
p.add_argument("--node", default="esp32-1")
p.add_argument("--durations", type=int, nargs="+", default=[10, 30, 60])
p.add_argument("--reps", type=int, default=3)
p.add_argument("--modes", nargs="+", default=["sf1", "qos1", "sf0"])
p.add_argument("--gap", type=int, default=1000, help="сынақ дабылдарының аралығы, мс")
p.add_argument("--pre", type=int, default=10)
p.add_argument("--post", type=int, default=10)
p.add_argument("--drain", type=int, default=90)
p.add_argument("--out", default="/work/lab/results/outage.csv")
p.add_argument("--method", choices=["wifi", "iptables", "hostwifi"], default="wifi",
               help="wifi: ESP32 өз Wi-Fi-ын ажыратады; hostwifi: хосттың (брокер тұрған ноутбуктың) Wi-Fi-ы "
                    "өшіріледі, ESP32 Wi-Fi-ға қосулы қалады (жол үзілісі; скрипт хостта іске қосылады)")
p.add_argument("--iface", default="en0", help="hostwifi: хосттың Wi-Fi интерфейсі")
a = p.parse_args()

N = a.node
lock = threading.Lock()
rx = {}          # seq -> dict(first receipt)
other = set()    # сынақтан басқа оқиғалардың seq-і (PIR, tamper): есептен шығарылады
last_hb = [0.0]
cfgok = [None]


def on_msg(c, u, m):
    now = time.time()
    kind = m.topic.split("/")[-1]
    try:
        d = json.loads(m.payload.decode() or "{}")
    except ValueError:
        return
    with lock:
        if kind == "alarm" and d.get("sensor") != "test" and "seq" in d:
            other.add(d["seq"])
        elif kind == "alarm" and d.get("sensor") == "test":
            s = d["seq"]
            if s not in rx:
                rx[s] = {"t": now, "age": d.get("age"), "try": d.get("try")}
        elif kind == "hb":
            last_hb[0] = now
        elif kind == "cfgok":
            cfgok[0] = d


cl = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="exp-outage")
cl.on_message = on_msg
cl.connect("localhost", 1883, keepalive=30)
cl.subscribe(f"site/{N}/#", qos=1)
cl.loop_start()


def fw(on):
    act = "-I" if on else "-D"
    for rule in (["INPUT", "-i", "eth0", "-p", "tcp", "--dport", "1883"],
                 ["OUTPUT", "-o", "eth0", "-p", "tcp", "--sport", "1883"]):
        subprocess.run(["iptables", act] + rule + ["-j", "DROP"], check=on)


def wait_online(timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if time.time() - last_hb[0] < 6:
            return True
        time.sleep(0.5)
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
    w.writerow(["run_start", "mode", "outage_s", "rep", "idx", "seq", "delivered", "delay_ms", "tries_at_rx", "rx_offset_s", "method"])

if a.method == "iptables":
    try:
        fw(False)
    except subprocess.CalledProcessError:
        pass


def host_wifi(on):
    subprocess.run(["networksetup", "-setairportpower", a.iface, "on" if on else "off"], check=True)


def host_ip():
    r = subprocess.run(["ipconfig", "getifaddr", a.iface], capture_output=True, text=True)
    return r.stdout.strip()

cur_clean = [None]
plan = [(m, d, r) for r in range(1, a.reps + 1) for d in a.durations for m in a.modes]
if not new:                      # бар жүгірістерді қайталамаймыз
    with open(a.out) as fr:
        done = {(row["mode"], int(row["outage_s"]), int(row["rep"])) for row in csv.DictReader(fr)}
    plan = [x for x in plan if x not in done]
print(f"{len(plan)} жүгіріс", flush=True)
for mode, D, rep in plan:
    if not wait_online():
        print("ESP32 онлайн емес, тоқтаймын", flush=True)
        break
    # sf1: кезек + орталықтың ACK-і (QoS 1); qos1: тек MQTT QoS 1, кезексіз; sf0: QoS 0, бір рет
    # qos1p: QoS 1 + persistent session (CleanSession = 0), кезексіз
    sf, qos, clean = {"sf1": (1, 1, 1), "qos1": (0, 1, 1), "sf0": (0, 0, 1), "qos1p": (0, 1, 0)}[mode]
    ok = send_cfg({"sf": sf, "qos": qos, "clear": 1, "test": 0, "armed": 0, "clean": clean})
    if not ok:
        print("cfg жауабы жоқ, өткіземін", flush=True)
        continue
    if cur_clean[0] != clean:    # түйін сессияны жаңа баптаумен қайта ашады: қосылғанын күтеміз
        time.sleep(2)
        last_hb[0] = 0.0
        if not wait_online(60):
            print("қайта қосылмады, тоқтаймын", flush=True)
            break
        cur_clean[0] = clean
    time.sleep(1)
    n = int((a.pre + D + a.post) * 1000 / a.gap)
    with lock:
        rx.clear()
        other.clear()
    run_start = time.time()
    send_cfg({"test": n, "gap": a.gap})
    time.sleep(a.pre)
    t_cut = time.time()
    if a.method == "wifi":      # ESP32 Wi-Fi-дан шын ажырайды (нысандағы байланыс үзілісі)
        cl.publish(f"site/{N}/cfg", json.dumps({"outage": D * 1000}), qos=1)
        time.sleep(D)
    elif a.method == "hostwifi":   # жол үзілісі: түйін Wi-Fi-да, бірақ брокерге жете алмайды
        host_wifi(False)
        time.sleep(D)
        host_wifi(True)
        t_on = time.time()
        while not host_ip() and time.time() - t_on < 60:   # хост желіге қайта қосылғанша
            time.sleep(0.2)
        print(f"   хост желіге {time.time() - t_on:.1f} с-та қайта қосылды, IP {host_ip()}", flush=True)
    else:                       # iptables (Docker прокси буферлейді: тек салыстыру үшін)
        fw(True)
        time.sleep(D)
        fw(False)
    t_restore = time.time()
    # дабылдар біткенше + жетуін күту
    deadline = t_restore + a.post + a.drain
    while time.time() < deadline:
        with lock:
            got = len(rx)
        if got >= n and time.time() > t_restore + a.post + 2:
            break
        if mode == "sf0" and time.time() > t_restore + a.post + 15:
            break
        time.sleep(0.5)
    with lock:
        seqs = sorted(rx)
        snapshot = dict(rx)
        oth = set(other)
    # seq нөмірлері ESP32-де өсіп отырады; бұл жүгірістің ең кіші seq-і = бастапқы
    # (алғашқы PRE секундтағы дабылдар үзіліске дейін жетеді)
    s0 = seqs[0] if seqs else 0
    delivered = 0
    test_seqs = []
    s = s0
    while len(test_seqs) < n:           # сынақтан басқа оқиғалардың нөмірлерін аттаймыз
        if s not in oth:
            test_seqs.append(s)
        s += 1
    for i, s in enumerate(test_seqs):
        r = snapshot.get(s)
        if r:
            delivered += 1
            w.writerow([f"{run_start:.3f}", mode, D, rep, i, s, 1, r["age"], r["try"], f"{r['t'] - run_start:.3f}", a.method])
        else:
            w.writerow([f"{run_start:.3f}", mode, D, rep, i, s, 0, "", "", "", a.method])
    f.flush()
    ages = sorted(snapshot[s]["age"] for s in snapshot)
    mx = ages[-1] if ages else 0
    print(f"{time.strftime('%H:%M:%S')} {mode} D={D}s rep={rep}: {delivered}/{n} жетті, ең көп кешігу {mx/1000:.1f} с", flush=True)
    time.sleep(3)

send_cfg({"armed": 1, "sf": 1, "qos": 1, "clean": 1})
f.close()
print("БІТТІ", flush=True)
