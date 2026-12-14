#!/usr/bin/env python3
"""Record all PETLIBRO traffic on an MQTT broker (read-only).

Connects to the broker, subscribes to dl/# and petlibro/#, and records every
message. No publishing, no device impersonation. Best with a broker user
that may only read.

Settings (env): MQTT_HOST, MQTT_PORT, MQTT_USER with MQTT_PASS or
MQTT_PASS_FILE (leave out for a broker without login), CAPTURE_DIR (default:
current directory).
Outputs: <CAPTURE_DIR>/luma_capture_<ts>.jsonl + .log
"""

from datetime import datetime
import json
import os
from pathlib import Path
import sys
import time

import paho.mqtt.client as mqtt

HOST = os.environ.get("MQTT_HOST", "localhost")
PORT = int(os.environ.get("MQTT_PORT", "1883"))
USER = os.environ.get("MQTT_USER")
_PASS_FILE = os.environ.get("MQTT_PASS_FILE", "")
PW = os.environ.get("MQTT_PASS") or (
    Path(_PASS_FILE).read_text().strip()
    if _PASS_FILE and os.path.exists(_PASS_FILE)
    else None
)
TOPICS = ["dl/#", "petlibro/#"]

TS = datetime.now().strftime("%Y%m%d_%H%M%S")
HERE = os.environ.get("CAPTURE_DIR", os.getcwd())
LOG = JSONL = None  # opened in main()


def now():
    return datetime.now().strftime("%H:%M:%S")


def both(m):
    print(m, flush=True)
    LOG.write(m + "\n")
    LOG.flush()


def direction(topic):
    if topic.endswith("/post"):
        return "device->cloud"
    if topic.endswith("/sub"):
        return "cloud->device"
    return "other"


def on_connect(c, u, f, rc, props=None):
    both(f"[{now()}] CONNECT rc={rc}")
    if not rc.is_failure:
        for t in TOPICS:
            c.subscribe(t, qos=0)


def on_subscribe(c, u, mid, rcs, props=None):
    both(f"[{now()}] SUBACK {[str(r) for r in rcs]}")


def on_message(c, u, m):
    raw = m.payload.decode("utf-8", "replace")
    try:
        data = json.loads(raw)
    except Exception:
        data = raw
    d = direction(m.topic)
    both(f"[{now()}] {d:13} {m.topic}")
    both(
        "    "
        + (json.dumps(data, ensure_ascii=False) if not isinstance(data, str) else data)[
            :600
        ]
    )
    JSONL.write(
        json.dumps(
            {
                "ts": time.time(),
                "hms": now(),
                "dir": d,
                "topic": m.topic,
                "payload": data,
            },
            ensure_ascii=False,
        )
        + "\n"
    )
    JSONL.flush()


def main():
    global LOG, JSONL
    if USER and not PW:
        print("MQTT_USER needs MQTT_PASS or MQTT_PASS_FILE", file=sys.stderr)
        sys.exit(2)
    with (
        open(os.path.join(HERE, f"luma_capture_{TS}.log"), "w") as LOG,
        open(os.path.join(HERE, f"luma_capture_{TS}.jsonl"), "w") as JSONL,
    ):
        run()


def run():
    c = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2, client_id=f"hass-dev-capture-{os.getpid()}"
    )
    if USER:
        c.username_pw_set(USER, PW)
    c.on_connect, c.on_subscribe, c.on_message = on_connect, on_subscribe, on_message
    both(f"[{now()}] connecting to {HOST}:{PORT} as {USER or 'anonymous'}")
    c.connect(HOST, PORT, keepalive=30)
    try:
        c.loop_forever()
    except KeyboardInterrupt:
        both(f"[{now()}] stopped")


if __name__ == "__main__":
    main()
