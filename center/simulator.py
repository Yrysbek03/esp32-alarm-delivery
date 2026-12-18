"""Датчик имитаторы (демо нұсқасы).

Бірнеше нысанды имитациялайды: әрқайсысы heartbeat жібереді және кездейсоқ
дабыл (қозғалыс, есік, tamper) шығарады. MQTT Last Will орнатылған: имитатор
кенет тоқтаса, брокер «offline» хабарын өзі жариялайды.

Қолданылуы:
  python simulator.py --objects 3
  python simulator.py --objects 1 --name nysan-1 --drop-after 30   # 30 с кейін heartbeat тоқтайды
"""
import argparse
import json
import random
import time
import uuid

import paho.mqtt.client as mqtt

p = argparse.ArgumentParser()
p.add_argument("--broker", default="localhost")
p.add_argument("--port", type=int, default=1883)
p.add_argument("--objects", type=int, default=3)
p.add_argument("--name", default=None, help="бір нысанның атауы (--objects 1 болса)")
p.add_argument("--hb", type=float, default=5.0)
p.add_argument("--rate", type=float, default=0.15, help="секундына бір нысаннан дабыл ықтималдығы")
p.add_argument("--drop-after", type=float, default=0, help="осы секундтан кейін heartbeat пен дабыл жіберуді тоқтату (байланыс үзілуін көрсету)")
a = p.parse_args()

SENSORS = ["PIR", "геркон", "tamper"]
names = [a.name] if a.name and a.objects == 1 else [f"nysan-{i + 1}" for i in range(a.objects)]
clients = {}
for n in names:
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"sim-{n}")
    c.will_set(f"site/{n}/status", json.dumps({"state": "offline"}), qos=1)
    c.connect(a.broker, a.port, keepalive=10)
    c.loop_start()
    clients[n] = c

start = time.time()
next_hb = 0.0
print("Имитатор іске қосылды:", ", ".join(names), "(тоқтату: Ctrl+C)")
try:
    while True:
        now = time.time()
        dropped = a.drop_after and now - start > a.drop_after
        if now >= next_hb and not dropped:
            for n, c in clients.items():
                c.publish(f"site/{n}/hb", json.dumps({"t": now}), qos=0)
            next_hb = now + a.hb
        for n, c in clients.items():
            if not dropped and random.random() < a.rate / 10:
                s = random.choice(SENSORS)
                c.publish(f"site/{n}/alarm", json.dumps({"id": str(uuid.uuid4()), "sensor": s, "t": time.time()}), qos=1)
                print(f"{time.strftime('%H:%M:%S')} {n}: {s}")
        time.sleep(0.1)
except KeyboardInterrupt:
    pass
