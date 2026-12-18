// ESP32 коммуникаторы: нысандағы датчиктер -> MQTT -> бақылау орталығы.
//
// Аймақтар (сыммен):
//   PIR HC-SR501 OUT -> GPIO27   (VCC -> VIN/5V, GND -> GND)
//   Геркон ИО-102-20 -> GPIO26 және GND (ішкі pull-up; есік ашылса HIGH)
//   Tamper SW-520D   -> GPIO25 және GND (ішкі pull-up; күйі өзгерсе дабыл)
//
// Негізгі қызметтер:
//   * Дабыл оқиғасы кезекке қойылады; орталық растау (ack) бермейінше
//     RESEND_MS сайын қайта жіберіледі (store-and-forward, sf=1).
//     sf=0 болса дабыл бір рет QoS 0-мен жіберіледі, растау күтілмейді.
//   * Heartbeat әр HB_MS сайын; MQTT Last Will -> site/<id>/status offline.
//   * Эксперимент: site/<id>/cfg тақырыбына {"test":N,"gap":мс} -> N сынақ дабылы.
//     {"sf":0|1}, {"hb":мс}, {"qos":0|1}, {"armed":0|1} баптаулары да сол жерден.
//   * Әр растауға метрика: site/<id>/metric {id, rtt, age, tries}
//       rtt  = соңғы жіберуден ack-қа дейін, мс (екі бағыт)
//       age  = оқиға пайда болғаннан ack-қа дейін, мс (үзілістегі күтуді қоса)
//
// Wi-Fi мен брокер мекенжайы secrets.h ішінде (secrets.h.example қараңыз).

#include <WiFi.h>
#include <MQTT.h>
#include <ESPmDNS.h>
#include "secrets.h"

#ifndef NODE_ID
#define NODE_ID "esp32-1"
#endif

const int PIN_PIR = 27, PIN_DOOR = 26, PIN_TAMPER = 25;

WiFiClient net;
MQTTClient mqtt(512);

String T_ALARM = String("site/") + NODE_ID + "/alarm";
String T_HB = String("site/") + NODE_ID + "/hb";
String T_STATUS = String("site/") + NODE_ID + "/status";
String T_ACK = String("site/") + NODE_ID + "/ack";
String T_CFG = String("site/") + NODE_ID + "/cfg";
String T_METRIC = String("site/") + NODE_ID + "/metric";

// Баптаулар (cfg арқылы өзгереді)
uint32_t HB_MS = 5000;
uint32_t RESEND_MS = 2000;
bool SF = true;      // store-and-forward
int QOS = 1;         // дабылдың MQTT QoS деңгейі
bool ARMED = true;
bool CLEAN = true;   // MQTT clean session (0 = persistent session, тәжірибе үшін)
int HBLOSS = 0;      // тәжірибе: heartbeat-ті әдейі жібермеу ықтималдығы, промилле (0..1000)
bool needReconnect = false;
uint32_t hbSkipped = 0;

// Кезек
struct Ev { uint32_t id; char sensor[8]; uint32_t born; uint32_t last; uint16_t tries; bool used; };
const int QN = 64;
Ev q[QN];
uint32_t nextId = 1;
uint32_t bootTag;    // қайта жүктелгенде id қайталанбас үшін
uint32_t dropped = 0;
// Callback ішінен publish() жасалмайды (кітапхана README: QoS > 0 болса deadlock қаупі).
// Жіберілетін хабарлар осы кезекке қойылып, loop() ішінде жіберіледі.
struct Out { char topic[40]; char msg[200]; int qos; bool used; };
const int ON = 12;
Out outbox[ON];
void defer(const String& topic, const char* msg, int qos) {
  for (int i = 0; i < ON; i++) if (!outbox[i].used) {
    strncpy(outbox[i].topic, topic.c_str(), 39); outbox[i].topic[39] = 0;
    strncpy(outbox[i].msg, msg, 199); outbox[i].msg[199] = 0;
    outbox[i].qos = qos; outbox[i].used = true; return;
  }
}
void flushOutbox() {
  if (!mqtt.connected()) return;
  for (int i = 0; i < ON; i++) if (outbox[i].used) {
    mqtt.publish(outbox[i].topic, outbox[i].msg, false, outbox[i].qos);
    outbox[i].used = false;
  }
}

// Сынақ дабылдары
uint32_t testLeft = 0, testGap = 1000, testNext = 0;

uint32_t lastHb = 0, hbSeq = 0, lastConnTry = 0;
uint32_t outageUntil = 0;
int outageReq = 0; uint32_t outageReqT = 0;   // тәжірибе: осы уақытқа дейін Wi-Fi әдейі ажыратулы
int lastDoor = -1, lastTamper = -1, lastPir = 0;
uint32_t pirLock = 0, doorT = 0, tamperT = 0;
const uint32_t TILT_MS = 1000, SHOCK_WIN_MS = 2000;
const int SHOCK_N = 2;                 // кемінде 2 бөлек соққы SHOCK_WIN_MS ішінде
const uint32_t BURST_GAP_MS = 150, DOOR_STABLE_MS = 300;
int doorRaw = -1;
int tamNormal = -1, shockCount = 0;
uint32_t shockStart = 0;
bool tiltActive = false, shockSent = false;

void enqueue(const char* sensor) {
  if (!ARMED && strcmp(sensor, "tilt") != 0 && strcmp(sensor, "shock") != 0 && strcmp(sensor, "test") != 0) return;  // tamper (tilt, shock) күзет өшірулі болса да жіберіледі
  for (int i = 0; i < QN; i++) if (!q[i].used) {
    q[i].used = true; q[i].id = nextId++; strncpy(q[i].sensor, sensor, 7); q[i].sensor[7] = 0;
    q[i].born = millis(); q[i].last = 0; q[i].tries = 0;
    Serial.printf("EVENT %u %s\n", q[i].id, sensor);
    return;
  }
  dropped++;
  Serial.println("QUEUE FULL");
}

bool sendEv(Ev& e) {
  char buf[160];
  snprintf(buf, sizeof(buf), "{\"id\":\"%08x-%u\",\"seq\":%u,\"sensor\":\"%s\",\"try\":%u,\"age\":%u,\"sf\":%d}",
           bootTag, e.id, e.id, e.sensor, e.tries + 1, millis() - e.born, SF ? 1 : 0);
  bool ok = mqtt.connected() && mqtt.publish(T_ALARM, buf, false, QOS);
  e.tries++; e.last = millis();
  return ok;
}

void pumpQueue() {
  uint32_t now = millis();
  for (int i = 0; i < QN; i++) if (q[i].used) {
    Ev& e = q[i];
    if (!SF) {                         // бір рет жіберіп, ұмытамыз
      bool ok = sendEv(e);
      Serial.printf("SENT %u ok=%d (no sf)\n", e.id, ok);
      e.used = false;
      continue;
    }
    if (!mqtt.connected()) continue;   // байланыс жоқ: кезекте күтеді
    if (e.tries == 0 || now - e.last >= RESEND_MS) sendEv(e);
  }
}

int jsonInt(const String& s, const char* key, int def) {
  String k = String("\"") + key + "\":";
  int i = s.indexOf(k);
  if (i < 0) return def;
  return s.substring(i + k.length()).toInt();
}

void onMsg(String& topic, String& payload) {
  uint32_t now = millis();
  if (topic == T_ACK) {
    // payload: {"seq":N,...}
    uint32_t seq = jsonInt(payload, "seq", 0);
    String tag = String(bootTag, HEX);
    if (payload.indexOf(tag) < 0) return;   // басқа жүктелудің ack-і
    for (int i = 0; i < QN; i++) if (q[i].used && q[i].id == seq) {
      char m[160];
      snprintf(m, sizeof(m), "{\"id\":\"%08x-%u\",\"rtt\":%u,\"age\":%u,\"tries\":%u,\"sensor\":\"%s\"}",
               bootTag, seq, now - q[i].last, now - q[i].born, q[i].tries, q[i].sensor);
      defer(T_METRIC, m, 0);
      Serial.printf("ACK %u rtt=%u age=%u tries=%u\n", seq, now - q[i].last, now - q[i].born, q[i].tries);
      q[i].used = false;
    }
  } else if (topic == T_CFG) {
    SF = jsonInt(payload, "sf", SF ? 1 : 0) != 0;
    QOS = jsonInt(payload, "qos", QOS);
    HB_MS = jsonInt(payload, "hb", HB_MS);
    RESEND_MS = jsonInt(payload, "resend", RESEND_MS);
    ARMED = jsonInt(payload, "armed", ARMED ? 1 : 0) != 0;
    HBLOSS = jsonInt(payload, "hbloss", HBLOSS);
    bool cl = jsonInt(payload, "clean", CLEAN ? 1 : 0) != 0;
    if (cl != CLEAN) { CLEAN = cl; needReconnect = true; }   // жаңа сессия баптауымен қайта қосылу
    int sl = jsonInt(payload, "sleep", -1);   // Wi-Fi қуат үнемдеу: 1 қосулы (әдепкі), 0 өшірулі
    int nd = jsonInt(payload, "nodelay", -1); // TCP Nagle: 1 өшірілген (NODELAY), 0 әдепкі
    if (nd >= 0) { net.setNoDelay(nd != 0); Serial.printf("TCP nodelay=%d\n", nd); }
    if (sl >= 0) { WiFi.setSleep(sl != 0); Serial.printf("WiFi sleep=%d\n", sl); }
    int t = jsonInt(payload, "test", 0);
    if (t > 0) { testLeft = t; testGap = jsonInt(payload, "gap", 1000); testNext = now; }
    int og = jsonInt(payload, "outage", 0);   // тәжірибе: Wi-Fi-ды og мс-қа ажырату
    if (og > 0) { outageReq = og; outageReqT = now; }   // loop() ішінде басталады: алдымен PUBACK кетсін
    if (jsonInt(payload, "clear", 0)) for (int i = 0; i < QN; i++) q[i].used = false;
    Serial.printf("CFG sf=%d qos=%d hb=%u resend=%u armed=%d test=%u gap=%u\n", SF, QOS, HB_MS, RESEND_MS, ARMED, testLeft, testGap);
    char c[160];
    snprintf(c, sizeof(c), "{\"sf\":%d,\"qos\":%d,\"hb\":%u,\"resend\":%u,\"armed\":%d,\"test\":%u,\"sleep\":%d,\"clean\":%d,\"hbloss\":%d}", SF, QOS, HB_MS, RESEND_MS, ARMED, testLeft, (int)WiFi.getSleep(), CLEAN, HBLOSS);
    defer(String("site/") + NODE_ID + "/cfgok", c, 1);
  }
}

void ensureConn() {
  if (outageUntil) return;                    // тәжірибедегі үзіліс
  if (WiFi.status() != WL_CONNECTED) return;  // WiFi өзі қайта қосылады
  if (mqtt.connected()) return;
  if (millis() - lastConnTry < 1000) return;
  lastConnTry = millis();
  // Брокер мекенжайы: "*.local" болса, mDNS арқылы әр қосылу алдында қайта анықталады
  String host = MQTT_HOST;
  if (host.endsWith(".local")) {
    IPAddress ip = MDNS.queryHost(host.substring(0, host.length() - 6), 1500);
    if (ip == IPAddress(0, 0, 0, 0)) { Serial.println("mDNS: broker not found"); return; }
    mqtt.setHost(ip, MQTT_PORT);
  }
  mqtt.setWill(T_STATUS.c_str(), "{\"state\":\"offline\"}", true, 1);
  if (mqtt.connect(NODE_ID)) {
    mqtt.subscribe(T_ACK, 1);
    mqtt.subscribe(T_CFG, 1);
    mqtt.publish(T_STATUS, "{\"state\":\"online\"}", true, 1);
    Serial.println("MQTT connected");
  }
}

void readSensors() {
  uint32_t now = millis();
  int pir = digitalRead(PIN_PIR);
  if (pir && !lastPir && now > pirLock) { enqueue("PIR"); pirLock = now + 3000; }
  lastPir = pir;

  // Есік: күй DOOR_STABLE_MS бойы тұрақты болғанда ғана қабылданады (геркон дірілін сүзу)
  int door = digitalRead(PIN_DOOR);
  if (door != doorRaw) { doorRaw = door; doorT = now; }
  if (doorRaw != lastDoor && now - doorT >= DOOR_STABLE_MS) {
    if (lastDoor != -1 && doorRaw == HIGH) enqueue("door");
    lastDoor = doorRaw;
  }
  // Tamper (SW-520D модулі): екі оқиғаға бөлінеді
  //   tilt  : DO күйі TILT_MS-тан ұзақ қалыпты күйден өзгеше тұрды (қорап жұлынды/құлады)
  //   shock : SHOCK_WIN_MS ішінде кемінде SHOCK_N ауысу (соққы, шайқау)
  //   бір реттік қысқа діріл еленбейді (жалған дабылды азайту)
  int tam = digitalRead(PIN_TAMPER);
  if (tamNormal < 0) tamNormal = tam;                  // іске қосылғандағы күй = қалыпты
  if (tam != lastTamper) {
    if (lastTamper != -1) {
      // бір соққы = ауысулар сериясы; жаңа серия алдыңғысынан BURST_GAP_MS-тан кейін басталады
      if (now - tamperT > BURST_GAP_MS) {
        if (now - shockStart > SHOCK_WIN_MS) { shockStart = now; shockCount = 0; }
        shockCount++;
        if (shockCount >= SHOCK_N && !shockSent) { enqueue("shock"); shockSent = true; }
      }
    }
    lastTamper = tam; tamperT = now;
  }
  if (now - shockStart > SHOCK_WIN_MS) shockSent = false;
  bool off = (tam != tamNormal) && (now - tamperT >= TILT_MS);
  if (off && !tiltActive) { enqueue("tilt"); tiltActive = true; }
  if (!off && tam == tamNormal && now - tamperT >= TILT_MS) tiltActive = false;
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_PIR, INPUT);
  pinMode(PIN_DOOR, INPUT_PULLUP);
  pinMode(PIN_TAMPER, INPUT_PULLUP);
  bootTag = esp_random();
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  // Диагностика: мақсатты желі көріне ме (басқа желілердің атауы шығарылмайды)
  int nScan = WiFi.scanNetworks();
  bool found = false;
  for (int i = 0; i < nScan; i++) if (WiFi.SSID(i) == WIFI_SSID) {
    found = true;
    Serial.printf("SCAN target found: ch=%d rssi=%d enc=%d\n", WiFi.channel(i), WiFi.RSSI(i), (int)WiFi.encryptionType(i));
  }
  if (!found) Serial.printf("SCAN target NOT found (%d networks seen, ssid len=%d)\n", nScan, (int)strlen(WIFI_SSID));
  WiFi.scanDelete();
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.print("WiFi");
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) { delay(250); Serial.print("."); }
  Serial.printf("\nWiFi status=%d (3=connected, 1=no ssid, 4=failed/wrong pass, 6=disconnected)", (int)WiFi.status());
  Serial.printf("\nIP %s, boot %08x\n", WiFi.localIP().toString().c_str(), bootTag);
  MDNS.begin(NODE_ID);
  mqtt.begin(net);
  if (!String(MQTT_HOST).endsWith(".local")) mqtt.setHost(MQTT_HOST, MQTT_PORT);
  mqtt.setOptions(10, CLEAN, 2000);  // keep-alive 10 с, clean session (cfg арқылы өзгереді), 2 с timeout
  mqtt.onMessage(onMsg);
}

void loop() {
  if (outageUntil && (int32_t)(millis() - outageUntil) >= 0) {
    outageUntil = 0;
    Serial.println("OUTAGE end, reconnecting");
    WiFi.setAutoReconnect(true);
    WiFi.begin(WIFI_SSID, WIFI_PASS);
  }
  mqtt.loop();
  if (outageReq && millis() - outageReqT >= 300) {   // тәжірибедегі үзілістің басы
    outageUntil = millis() + outageReq;
    Serial.printf("OUTAGE %d ms\n", outageReq);
    outageReq = 0;
    WiFi.setAutoReconnect(false);
    WiFi.disconnect(false, false);
  }
  if (needReconnect) {          // clean session өзгерді: сессияны жаңа баптаумен қайта ашамыз
    needReconnect = false;
    mqtt.setOptions(10, CLEAN, 2000);
    mqtt.disconnect();
    Serial.printf("RECONNECT clean=%d\n", CLEAN);
  }
  ensureConn();
  readSensors();

  uint32_t now = millis();
  if (testLeft && now >= testNext) { enqueue("test"); testLeft--; testNext = now + testGap; }
  if (now - lastHb >= HB_MS) {
    lastHb = now;
    if (HBLOSS > 0 && (int)(esp_random() % 1000) < HBLOSS) {   // тәжірибе: heartbeat жоғалды
      hbSeq++; hbSkipped++;
    } else if (mqtt.connected()) {
      char b[96];
      snprintf(b, sizeof(b), "{\"seq\":%u,\"q\":%d,\"rssi\":%d}", hbSeq++, 0, WiFi.RSSI());
      mqtt.publish(T_HB, b, false, 0);
    }
  }
  pumpQueue();
  flushOutbox();

  if (Serial.available()) {   // Serial арқылы: 't' сынақ дабылы, 's' күйі
    char c = Serial.read();
    if (c == 't') enqueue("test");
    if (c == 'p') Serial.printf("PINS pir27=%d door26=%d tamper25=%d (normal=%d)\n", digitalRead(PIN_PIR), digitalRead(PIN_DOOR), digitalRead(PIN_TAMPER), tamNormal);
    if (c == 's') {
      int n = 0; for (int i = 0; i < QN; i++) n += q[i].used;
      Serial.printf("STATE wifi=%d mqtt=%d queue=%d dropped=%u sf=%d\n", WiFi.status() == WL_CONNECTED, mqtt.connected(), n, dropped, SF);
    }
  }
  delay(5);
}
