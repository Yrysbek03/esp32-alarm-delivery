# Reliable alarm delivery from a low-cost IoT node to a security monitoring center

Code, firmware and measurement data for the paper
*"Reliable Alarm Delivery from a Low-Cost IoT Node to a Security Monitoring Center: Store-and-Forward over MQTT with EN 50136-Based Link Supervision"*
(submitted to the 2027 IEEE 4th International Student Conference on Digital Generation).

An ESP32 node with three wired zones (PIR motion, door reed switch, tilt/shock tamper) reports alarms
to a monitoring center over MQTT. Two application-level mechanisms are evaluated:

* **store-and-forward**: every alarm stays in a RAM queue (64 entries) and is resent every 2 s until the
  center returns an application-level acknowledgment;
* **link supervision**: a heartbeat every *H* seconds; the center reports a failure when no heartbeat
  has arrived for a threshold time, chosen against the EN 50136-1 reporting-time categories.

Source comments are partly in Kazakh.

## Repository layout

| Path | Content |
|---|---|
| `firmware/node_esp32/` | Arduino sketch for the ESP32 node (Arduino core for ESP32, library `arduino-mqtt` 2.6.0 by 256dpi). Copy `secrets.h.example` to `secrets.h`. |
| `center/center.py` | Monitoring center: MQTT client, ACK and de-duplication, heartbeat watchdog (k = 2 and k = 3), SQLite log, web operator console on port 8080. |
| `center/simulator.py`, `run_demo.sh` | Software-only demo with simulated sites. |
| `lab/Dockerfile`, `lab/mosquitto_lab.conf` | Test environment: Mosquitto (TCP_NODELAY) and the center in one container. |
| `lab/exp_outage.py` | Experiment 1: link outage (node disconnects its own Wi-Fi, or `--method hostwifi` switches off the broker host's Wi-Fi). Modes: `sf1` store-and-forward, `qos1` QoS 1 clean session, `qos1p` QoS 1 persistent session, `sf0` QoS 0. |
| `lab/exp_heartbeat.py` | Experiment 2: sudden node failure (ESP32 held in reset through the USB-UART RTS line). |
| `lab/exp_hbloss.py` | Experiment 3: heartbeats suppressed at the node with probability *p*; share of gaps reported as failures. |
| `lab/analyze_*.py`, `lab/fig_architecture.py` | Tables and figures. |
| `data/` | Raw results (see below). |
| `figures/` | Figures used in the paper. |

## Data

| File | One row per | Columns |
|---|---|---|
| `outage_wifi.csv` | test alarm, node-side Wi-Fi outage (60 runs) | run start, mode, outage length (s), repetition, alarm index, sequence number, delivered (0/1), delay (ms, node-side age at ACK), attempts, arrival offset, method |
| `outage_path.csv` | test alarm, broker-host Wi-Fi outage (12 runs) | same |
| `outage_wifi_excluded_runs.csv` | alarms of three runs excluded as abnormal (laptop left unattended) | same |
| `outage_check_newfw.csv` | control run after firmware corrections | same |
| `heartbeat.csv` | node failure run (15 runs) | failure time, H, repetition, last heartbeat before failure, LWT arrival, detection times for k = 2 and 3 (predicted from the last heartbeat and logged by the center), recovery time |
| `hbloss_gaps.csv` | gap between received heartbeats (H = 5 s, p = 0.2) | times, number of missing heartbeats, gap length, whether k = 2 / k = 3 reported a failure |
| `summary_*.csv` | aggregated results | |
| `center_log.db` | SQLite log of the center (events, metrics, link states, operator actions) | |
| `logs_*.txt` | console output of the experiment scripts | |

## Reproducing

1. Flash the node: `arduino-cli compile --fqbn esp32:esp32:esp32 firmware/node_esp32` and `arduino-cli upload ... -p <port>`.
2. Start the lab container from `lab/` (build the image, mount the repository at `/work`, publish ports 1883 and 8080) and run
   `python /work/center/center.py --db /work/lab/lab.db --bind 0.0.0.0` inside it.
3. Run the experiments, e.g. `python lab/exp_outage.py --durations 10 30 60 --reps 5 --out data/outage_wifi.csv`
   (inside the container), `python lab/exp_heartbeat.py --hb 5 10 30 --reps 5` and
   `python lab/exp_hbloss.py --hb 5 --loss 200 --minutes 45` (on the host, ESP32 on USB).
4. `python lab/analyze_outage.py`, `python lab/analyze_heartbeat.py`.

Paths in the scripts follow the original working copy (`/work/lab/...`, `lab/results/...`); adjust them with the
command-line options.

## Limitations

One node, one laptop, a home Wi-Fi network; queue in RAM; no TLS; no second (GSM) path. The comparison with
EN 50136-1 concerns timing only and is not a certification.

## License

MIT (see `LICENSE`).
