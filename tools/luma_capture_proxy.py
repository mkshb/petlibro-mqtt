#!/usr/bin/env python3
"""Plain-MQTT capture proxy for PETLIBRO devices (written for the Luma, PLLB001).

The Luma falls back to unencrypted MQTT on 1883 when it cannot reach 8883.
Point mqtt.us.petlibro.com at the host running this script (or redirect the
device's port 1883 to it) and block the Luma from reaching the cloud on 8883.
The Luma then connects here in clear text; this script forwards every packet
to the real cloud and logs it. Devices that speak plain MQTT on 1883 anyway
(some fountains) only need the redirect.

No third-party packages. Python 3.9+.

Environment:
  LUMA_SERIAL     serial number of the device, only shown in the log
                  (optional; the device's CONNECT shows it as well)
  CAPTURE_PORT    port to listen on (default 1883)
  CAPTURE_DIR     folder for the outputs (default: next to this script)
  CAPTURE_PREFIX  file name prefix (default luma_capture)
  CLOUD_HOST      cloud broker to forward to (default mqtt.us.petlibro.com);
                  the fixed addresses below are the fallback

Outputs:
  <prefix>_<ts>.log    human-readable
  <prefix>_<ts>.jsonl  one JSON record per MQTT PUBLISH (for parsing)
  <prefix>_creds.txt   device MQTT username/password (0600), not printed

Stop with Ctrl-C.
"""

import asyncio
import contextlib
from datetime import datetime
import json
import os
import socket
import time

LISTEN_PORT = int(os.environ.get("CAPTURE_PORT", "1883"))
CLOUD_PORT = 1883
SERIAL = os.environ.get("LUMA_SERIAL", "")
CLOUD_HOST = os.environ.get("CLOUD_HOST", "mqtt.us.petlibro.com")
# Real cloud endpoints (AWS Global Accelerator for mqtt.us.petlibro.com),
# tried in order when CLOUD_HOST does not resolve.
CLOUD_IPS = ["76.223.107.87", "3.33.173.119", "75.2.29.52", "13.248.160.32"]

TS = datetime.now().strftime("%Y%m%d_%H%M%S")
HERE = os.environ.get("CAPTURE_DIR") or os.path.dirname(os.path.abspath(__file__))
PREFIX = os.environ.get("CAPTURE_PREFIX", "luma_capture")
LOG = JSONL = None  # opened in main()


def now():
    return datetime.now().strftime("%H:%M:%S")


def log(msg):
    LOG.write(msg + "\n")
    LOG.flush()


def both(msg):
    print(msg, flush=True)
    log(msg)


def _varlen(buf, i):
    """Read the MQTT remaining-length varint.

    Returns (value, new_index), or (None, i) if the buffer is incomplete.
    """
    mult, val, start = 1, 0, i
    while True:
        if i >= len(buf):
            return None, start
        b = buf[i]
        i += 1
        val += (b & 0x7F) * mult
        if not (b & 0x80):
            return val, i
        mult *= 128
        if mult > 128**4:
            return None, start


def _str(buf, i):
    n = (buf[i] << 8) | buf[i + 1]
    return buf[i + 2 : i + 2 + n].decode("utf-8", "replace"), i + 2 + n


def packets(buf):
    """Yield complete MQTT packets from a bytes buffer; return the remainder."""
    out, i = [], 0
    while i < len(buf):
        if i + 1 >= len(buf):
            break
        hdr = buf[i]
        rl, j = _varlen(buf, i + 1)
        if rl is None:
            break
        if j + rl > len(buf):
            break
        out.append((hdr, buf[j : j + rl]))
        i = j + rl
    return out, buf[i:]


def handle_packet(direction, hdr, body):
    ptype = hdr >> 4
    if ptype == 3:  # PUBLISH
        qos = (hdr >> 1) & 3
        topic, k = _str(body, 0)
        if qos:
            k += 2  # packet id
        payload = body[k:].decode("utf-8", "replace")
        try:
            data = json.loads(payload)
            pretty = json.dumps(data, ensure_ascii=False)
        except Exception:
            data = None
            pretty = payload[:400]
        both(f"[{now()}] {direction}  {topic}")
        log(
            json.dumps(data, indent=2, ensure_ascii=False)
            if data is not None
            else pretty
        )
        JSONL.write(
            json.dumps(
                {
                    "ts": time.time(),
                    "hms": now(),
                    "dir": direction,
                    "topic": topic,
                    "payload": data if data is not None else payload,
                },
                ensure_ascii=False,
            )
            + "\n"
        )
        JSONL.flush()
    elif ptype == 1:  # CONNECT
        try:
            pname, k = _str(body, 0)
            k += 1  # protocol level
            flags = body[k]
            k += 3  # flags + keepalive(2)
            cid, k = _str(body, k)
            user = pw = ""
            if flags & 0x80:
                user, k = _str(body, k)
            if flags & 0x40:
                pw, k = _str(body, k)
            both(f"[{now()}] CONNECT client={cid}")
            if user:
                fd = os.open(
                    os.path.join(HERE, f"{PREFIX}_creds.txt"),
                    os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                    0o600,
                )
                os.write(
                    fd, f"username={user}\npassword={pw}\nclientid={cid}\n".encode()
                )
                os.close(fd)
                log(f"[{now()}] CONNECT creds written to {PREFIX}_creds.txt")
        except Exception as e:
            log(f"[{now()}] CONNECT parse error: {e}")
    elif ptype == 2:  # CONNACK
        code = body[1] if len(body) > 1 else None
        both(f"[{now()}] CONNACK ({direction}) return code {code}")
    elif ptype == 8:  # SUBSCRIBE
        try:
            k = 2
            filters = []
            while k < len(body):
                f, k = _str(body, k)
                k += 1  # qos
                filters.append(f)
            both(f"[{now()}] SUBSCRIBE ({direction}) " + ", ".join(filters))
        except Exception as e:
            log(f"[{now()}] SUBSCRIBE parse error: {e}")


async def pipe(reader, writer, direction):
    buf = b""
    try:
        while True:
            data = await reader.read(4096)
            if not data:
                break
            writer.write(data)
            await writer.drain()
            buf += data
            pkts, buf = packets(buf)
            for hdr, body in pkts:
                try:
                    handle_packet(direction, hdr, body)
                except Exception as e:
                    log(f"[{now()}] parse error {direction}: {e}")
    except Exception as e:
        log(f"[{now()}] pipe {direction} ended: {e}")
    finally:
        with contextlib.suppress(Exception):
            writer.close()


async def handle_device(d_reader, d_writer):
    peer = d_writer.get_extra_info("peername")
    both(f"[{now()}] device connected from {peer}")
    cloud_r = cloud_w = None
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            CLOUD_HOST, CLOUD_PORT, family=socket.AF_INET, type=socket.SOCK_STREAM
        )
        ips = list(dict.fromkeys(info[4][0] for info in infos))
    except OSError as e:
        log(f"[{now()}] resolving {CLOUD_HOST} failed: {e}")
        ips = []
    for ip in ips + [ip for ip in CLOUD_IPS if ip not in ips]:
        try:
            cloud_r, cloud_w = await asyncio.wait_for(
                asyncio.open_connection(ip, CLOUD_PORT), timeout=8
            )
            both(f"[{now()}] forwarding to cloud {ip}:{CLOUD_PORT}")
            break
        except Exception as e:
            log(f"[{now()}] cloud {ip} failed: {e}")
    if not cloud_w:
        both(f"[{now()}] no cloud reachable, dropping")
        d_writer.close()
        return
    await asyncio.gather(
        pipe(d_reader, cloud_w, "device->cloud"),
        pipe(cloud_r, d_writer, "cloud->device"),
    )
    both(f"[{now()}] session closed")


async def main():
    global LOG, JSONL
    with (
        open(os.path.join(HERE, f"{PREFIX}_{TS}.log"), "w") as LOG,
        open(os.path.join(HERE, f"{PREFIX}_{TS}.jsonl"), "w") as JSONL,
    ):
        await serve()


async def serve():
    srv = await asyncio.start_server(handle_device, "0.0.0.0", LISTEN_PORT)
    both(
        f"[{now()}] listening on 0.0.0.0:{LISTEN_PORT}, "
        f"serial {SERIAL or 'any'}, cloud {CLOUD_HOST}"
    )
    both(f"[{now()}] logs: {HERE}/{PREFIX}_{TS}.log / .jsonl")
    async with srv:
        await srv.serve_forever()


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
    print(f"[{now()}] stopped")
