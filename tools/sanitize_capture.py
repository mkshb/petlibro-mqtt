#!/usr/bin/env python3
"""Turn a raw Luma MQTT capture into a fixture that is safe to commit.

A raw capture (luma_capture_*.jsonl from local_capture.py or
luma_capture_proxy.py) contains secrets: short-lived AWS keys, the device's
HTTP token, pre-signed upload URLs, the serial number, the TUTK UID, the MAC
address and the Wi-Fi name. This script:

  - drops exact duplicates (same direction, topic and payload; bridges can
    echo messages). The msgId alone is not unique, see docs/protocol.md,
  - replaces the serial number everywhere (topics, msgIds, paths) by a fake one,
  - replaces secret or personal values by "<redacted>",
  - keeps everything else unchanged, so the fixture still exercises the parser.

Usage:
  sanitize_capture.py <raw.jsonl> <out.jsonl> [--examples <dir>]

With --examples it also writes the largest example per message type
(direction, topic suffix, cmd) to <dir>/<direction>__<cmd>.json.
"""

import argparse
import json
import os
import re
import sys

FAKE_SERIAL = "LB0102030000DEADBEEF"
FAKE_UID = "AAAAAAAAAAAAAAAAAAAA"
FAKE_MAC = "00:00:00:00:00:00"

SERIAL_RE = re.compile(r"LB[0-9A-F]{18}")
# Private LAN addresses (e.g. the DNS list in DIAG_LOG_REPORT_EVENT).
PRIVATE_IP_RE = re.compile(
    r"\b(?:10|192\.168|172\.(?:1[6-9]|2\d|3[01]))(?:\.\d{1,3}){2,3}\b"
)
# Keys whose string values are secret or personal.
REDACT_KEYS = {
    "token",
    "s3token",
    "accessKeyId",
    "secretAccessKey",
    "uploadUrl",
    "key",
    "s3path",
    "wifiSsid",
    "password",
    "username",
}


def scrub(value, key=None):
    if isinstance(value, dict):
        return {k: scrub(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    if isinstance(value, str):
        if key in REDACT_KEYS:
            return "<redacted>"
        if key == "uuid":
            return FAKE_UID
        if key == "mac":
            return FAKE_MAC
        return PRIVATE_IP_RE.sub("192.0.2.1", SERIAL_RE.sub(FAKE_SERIAL, value))
    return value


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("raw")
    ap.add_argument("out")
    ap.add_argument("--examples")
    args = ap.parse_args()

    seen, examples, kept = set(), {}, 0
    with open(args.raw) as src, open(args.out, "w") as dst:
        for line in src:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            payload = rec.get("payload")
            if isinstance(payload, dict) and payload.get("msgId"):
                ident = (
                    rec.get("dir"),
                    rec.get("topic"),
                    json.dumps(payload, sort_keys=True),
                )
                if ident in seen:
                    continue
                seen.add(ident)
            clean = {
                "ts": rec.get("ts"),
                "hms": rec.get("hms"),
                "dir": rec.get("dir"),
                "topic": SERIAL_RE.sub(FAKE_SERIAL, rec.get("topic", "")),
                "payload": scrub(payload),
            }
            dst.write(json.dumps(clean, ensure_ascii=False) + "\n")
            kept += 1
            if args.examples and isinstance(clean["payload"], dict):
                cmd = clean["payload"].get("cmd", "none")
                # Keep the largest message per type (e.g. the full attribute set).
                prev = examples.get((clean["dir"], cmd))
                if prev is None or len(json.dumps(clean)) > len(json.dumps(prev)):
                    examples[(clean["dir"], cmd)] = clean

    if args.examples:
        os.makedirs(args.examples, exist_ok=True)
        for (direction, cmd), rec in examples.items():
            name = f"{direction.replace('->', '_to_')}__{cmd}.json"
            with open(os.path.join(args.examples, name), "w") as fh:
                json.dump(
                    {"topic": rec["topic"], "payload": rec["payload"]},
                    fh,
                    ensure_ascii=False,
                    indent=2,
                )
                fh.write("\n")

    print(f"kept {kept} messages, {len(examples)} examples", file=sys.stderr)
    # Fail loudly if anything that looks like the real secrets survived.
    with open(args.out) as fh:
        text = fh.read()
    leaks = [
        p
        for p in (r"ASIA[0-9A-Z]{12}", r"AKIA[0-9A-Z]{12}", r"X-Amz-Signature")
        if re.search(p, text)
    ]
    if leaks:
        print(f"LEAK CHECK FAILED: {leaks}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
