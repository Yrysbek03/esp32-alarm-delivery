"""Бақылау орталығы (демо нұсқасы).

MQTT брокерінен дабылдар мен heartbeat хабарларын қабылдайды, SQLite-қа жазады,
heartbeat келмей қалса байланыс үзілді деп белгілейді, екі датчик қысқа уақыт
ішінде іске қосылса дабылды «расталған» деп санайды және нәтижені
http://localhost:8080 бетінде көрсетеді.
"""
import argparse
from urllib.parse import parse_qs, urlparse
import html
import json
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import paho.mqtt.client as mqtt

p = argparse.ArgumentParser()
p.add_argument("--broker", default="localhost")
p.add_argument("--port", type=int, default=1883)
p.add_argument("--http", type=int, default=8080)
p.add_argument("--hb", type=float, default=5.0, help="күтілетін heartbeat аралығы, с")
p.add_argument("--k", type=int, default=2, help="қатарынан неше heartbeat келмесе үзілді деп саналады")
p.add_argument("--window", type=float, default=20.0, help="екі датчикпен растау терезесі, с")
p.add_argument("--db", default="center.db")
p.add_argument("--bind", default="127.0.0.1", help="веб-беттің интерфейсі (Docker ішінде 0.0.0.0)")
a = p.parse_args()

db = sqlite3.connect(a.db, check_same_thread=False)
db.execute("CREATE TABLE IF NOT EXISTS events(id TEXT, obj TEXT, sensor TEXT, kind TEXT, t_sent REAL, t_recv REAL, status TEXT)")
db.execute("CREATE TABLE IF NOT EXISTS metrics(id TEXT, obj TEXT, sensor TEXT, rtt_ms REAL, age_ms REAL, tries INTEGER, t_recv REAL)")
db.execute("CREATE TABLE IF NOT EXISTS links(obj TEXT, event TEXT, t REAL, detail TEXT)")
# Оператор әрекеттері (аудит ізі): ack = қабылдадым, dispatch = жедел топ жіберілді,
# true / false = жабылды (шын оқиға / жалған дабыл)
db.execute("CREATE TABLE IF NOT EXISTS ops(id TEXT, obj TEXT, action TEXT, t REAL)")
db.commit()
seen = {}      # obj -> set(id): қайта жіберілген дабылды бір рет тіркеу
lock = threading.Lock()
objects = {}   # obj -> {"last_hb": t, "online": bool, "lost_at": t}
recent = {}    # obj -> list of (t_recv, zone)
# Бір физикалық датчиктен шығатын оқиғалар бір аймақ болып саналады (растау үшін)
ZONE = {"tilt": "tamper", "shock": "tamper", "tamper": "tamper"}
log = []       # last events for the page


def add_log(row):
    log.insert(0, row)
    del log[60:]


def on_connect(c, u, flags, rc, props=None):
    c.subscribe("site/+/alarm", qos=1)
    c.subscribe("site/+/hb", qos=0)
    c.subscribe("site/+/status", qos=1)
    c.subscribe("site/+/metric", qos=0)
    c.subscribe("site/+/cfgok", qos=1)   # түйіннің нақты heartbeat аралығы осыдан алынады


def on_message(c, u, m):
    now = time.time()
    obj = m.topic.split("/")[1]
    kind = m.topic.split("/")[2]
    try:
        d = json.loads(m.payload.decode() or "{}")
    except ValueError:
        d = {}
    with lock:
        o = objects.setdefault(obj, {"last_hb": now, "online": True, "lost_at": None, "hb": a.hb})
        if kind == "cfgok":
            if d.get("hb"):
                o["hb"] = d["hb"] / 1000.0
                o["last_hb"] = now   # аралық өзгергенде есепті жаңадан бастаймыз
            return
        if kind == "metric":
            db.execute("INSERT INTO metrics VALUES(?,?,?,?,?,?,?)", (d.get("id"), obj, d.get("sensor"), d.get("rtt"), d.get("age"), d.get("tries"), now))
            db.commit()
            return
        if kind == "hb":
            if not o["online"] or o.get("hbdown"):
                db.execute("INSERT INTO links VALUES(?,?,?,?)", (obj, "up", now, "hb"))
                db.commit()
                add_log({"t": now, "obj": obj, "sensor": "-", "lat": None, "status": "байланыс қалпына келді"})
            o.update(last_hb=now, online=True, k3=False, hbdown=False)
            return
        if kind == "status":
            if d.get("state") == "offline":  # MQTT Last Will
                o.update(online=False, lost_at=now)
                db.execute("INSERT INTO links VALUES(?,?,?,?)", (obj, "down", now, "lwt"))
                db.commit()
                add_log({"t": now, "obj": obj, "sensor": "-", "lat": None, "status": "байланыс үзілді (Last Will)"})
            return
        sensor = d.get("sensor", "?")
        eid = d.get("id")
        if "seq" in d:  # ESP32 коммуникаторы: растау (ack) жібереміз
            c.publish(f"site/{obj}/ack", json.dumps({"id": eid, "seq": d["seq"]}), qos=1)
        ids = seen.setdefault(obj, set())
        if eid in ids:
            return  # қайта жіберілген, бұрын тіркелген
        ids.add(eid)
        t_sent = d.get("t", now)
        zone = ZONE.get(sensor, sensor)
        lst = [x for x in recent.get(obj, []) if now - x[0] <= a.window]
        others = {z for _, z in lst if z != zone}
        status = "РАСТАЛДЫ (2 аймақ)" if others else "күтуде (1 аймақ)"
        lst.append((now, zone))
        recent[obj] = lst
        lat = (now - t_sent) * 1000
        db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?)", (d.get("id"), obj, sensor, kind, t_sent, now, status))
        db.commit()
        add_log({"t": now, "obj": obj, "sensor": sensor, "lat": lat if "t" in d else None, "status": status,
                 "id": eid, "ops": {}})


def watchdog():
    while True:
        now = time.time()
        with lock:
            for obj, o in objects.items():
                # heartbeat бойынша анықтау Last Will-ден тәуелсіз (бөлек жалауша)
                if not o.get("hbdown") and now - o["last_hb"] > a.k * o.get("hb", a.hb):
                    o.update(online=False, lost_at=now, hbdown=True)
                    db.execute("INSERT INTO links VALUES(?,?,?,?)", (obj, "down", now, f"hb {now - o['last_hb']:.2f}"))
                    db.commit()
                    add_log({"t": now, "obj": obj, "sensor": "-", "lat": None,
                             "status": f"байланыс үзілді (heartbeat {now - o['last_hb']:.1f} с келмеді)"})
                # салыстыру үшін k = 3 шегі де тіркеледі (күйге әсер етпейді)
                if o.get("hbdown") and not o.get("k3") and now - o["last_hb"] > 3 * o.get("hb", a.hb):
                    o["k3"] = True
                    db.execute("INSERT INTO links VALUES(?,?,?,?)", (obj, "down_k3", now, f"hb {now - o['last_hb']:.2f}"))
                    db.commit()
        time.sleep(0.1)


PAGE = """<!doctype html><html lang="kk"><head><meta charset="utf-8"><meta http-equiv="refresh" content="2">
<title>Бақылау орталығы</title><style>
body{font-family:-apple-system,Segoe UI,Arial,sans-serif;margin:24px;background:#f4f6f8;color:#1f2933}
h1{margin:0 0 4px;font-size:24px} .sub{color:#6b7785;margin-bottom:18px}
.grid{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:20px}
.card{background:#fff;border-radius:10px;padding:12px 16px;min-width:150px;box-shadow:0 1px 3px rgba(0,0,0,.08)}
.on{color:#2e8b57;font-weight:700}.off{color:#c0392b;font-weight:700}
a.b{display:inline-block;padding:3px 8px;margin:1px;border:1px solid #2f7f8c;border-radius:5px;color:#2f7f8c;text-decoration:none;font-size:13px}
a.b:hover{background:#2f7f8c;color:#fff}.done{color:#6b7785;font-size:13px}
table{border-collapse:collapse;width:100%;background:#fff;border-radius:10px;overflow:hidden}
th,td{padding:7px 10px;border-bottom:1px solid #e3e8ec;text-align:left;font-size:14px}
th{background:#2f7f8c;color:#fff}.ok{color:#2e8b57;font-weight:700}.warn{color:#9a6b00}.bad{color:#c0392b;font-weight:700}
</style></head><body><h1>Бақылау орталығы</h1>
<div class="sub">heartbeat @HB@ с, үзілу шегі @LIM@ с (@K@ heartbeat), растау терезесі @WIN@ с</div>
<div class="grid">@CARDS@</div><table><tr><th>Уақыт</th><th>Нысан</th><th>Датчик</th><th>Жету уақыты, мс</th><th>Күйі</th><th>Оператор</th></tr>@ROWS@</table></body></html>"""

OPS = [("ack", "Қабылдадым"), ("dispatch", "Жедел топ жіберілді"), ("true", "Жабу: шын"), ("false", "Жабу: жалған")]
OPNAME = dict(OPS)


def ops_cell(e):
    if e.get("id") is None or e["sensor"] == "-":
        return ""
    done = e["ops"]
    parts = [f'<span class="done">{OPNAME[k]} {time.strftime("%H:%M:%S", time.localtime(t))}</span>' for k, t in done.items()]
    closed = "true" in done or "false" in done
    if not closed:
        nxt = ["ack"] if "ack" not in done else (["dispatch", "true", "false"] if "dispatch" not in done else ["true", "false"])
        q = html.escape(str(e["id"]))
        parts += [f'<a class="b" href="/op?id={q}&a={k}">{OPNAME[k]}</a>' for k in nxt]
    return "<br>".join(parts)


class H(BaseHTTPRequestHandler):
    def log_message(self, *x):
        pass

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/op":
            q = parse_qs(u.query)
            eid, act = q.get("id", [""])[0], q.get("a", [""])[0]
            with lock:
                for e in log:
                    if str(e.get("id")) == eid and act in OPNAME and act not in e["ops"]:
                        now = time.time()
                        e["ops"][act] = now
                        db.execute("INSERT INTO ops VALUES(?,?,?,?)", (eid, e["obj"], act, now))
                        db.commit()
                        break
            self.send_response(303)
            self.send_header("Location", "/")
            self.end_headers()
            return
        with lock:
            cards = "".join(
                f'<div class="card"><b>{html.escape(n)}</b><br><span class="{"on" if o["online"] else "off"}">'
                f'{"байланыста" if o["online"] else "БАЙЛАНЫС ЖОҚ"}</span></div>' for n, o in sorted(objects.items()))
            rows = ""
            for e in log:
                cls = "ok" if "РАСТАЛДЫ" in e["status"] else "bad" if "үзілді" in e["status"] else "warn"
                lat = "" if e["lat"] is None else f'{e["lat"]:.0f}'
                rows += (f'<tr><td>{time.strftime("%H:%M:%S", time.localtime(e["t"]))}</td><td>{html.escape(e["obj"])}</td>'
                         f'<td>{html.escape(e["sensor"])}</td><td>{lat}</td><td class="{cls}">{html.escape(e["status"])}</td><td>{ops_cell(e)}</td></tr>')
        body = (PAGE.replace("@HB@", f"{a.hb:.0f}").replace("@LIM@", f"{a.k * a.hb:.0f}").replace("@K@", str(a.k))
                .replace("@WIN@", f"{a.window:.0f}").replace("@CARDS@", cards or "<i>нысан әлі жоқ</i>").replace("@ROWS@", rows))
        b = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="center")
c.on_connect = on_connect
c.on_message = on_message
c.connect(a.broker, a.port, keepalive=10)
c.loop_start()  # paho үзілсе өзі қайта қосылады
threading.Thread(target=watchdog, daemon=True).start()
print(f"Бақылау орталығы: http://localhost:{a.http}")
ThreadingHTTPServer((a.bind, a.http), H).serve_forever()
