# Тәжірибе ортасы: брокер + бақылау орталығы бір контейнерде.
# Үзіліс пен желі сапасы тек eth0-да (ESP32 трафигі) басқарылады: iptables, tc netem.
FROM python:3.12-alpine
RUN apk add --no-cache mosquitto mosquitto-clients iptables iproute2 iproute2-tc sqlite \
 && pip install --no-cache-dir paho-mqtt==2.1.0
WORKDIR /work
EXPOSE 1883 8080
CMD ["sh", "-c", "mosquitto -c /work/lab/mosquitto_lab.conf"]
