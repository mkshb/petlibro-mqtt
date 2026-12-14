#!/usr/bin/env python3
"""Summarise a Luma MQTT capture (luma_capture_*.jsonl from luma_capture_proxy.py).

Prints:
  - topics seen per direction
  - device->cloud (state uplink): every field ever seen, with a sample value,
    and which fields actually CHANGED during the capture (the live state)
  - cloud->device (commands): each distinct command payload with time + topic
  - a guess of the cloud-API meaning for known fields (our semantic map)

Usage: parse_capture.py <capture.jsonl>
"""

from collections import defaultdict
import json
import sys

# Cloud-API field -> meaning (from the reverse-engineered HTTP API). MQTT field
# names are often the same or a close variant; used only as a hint.
SEMANTIC = {
    "doorState": "waste bin door (OPEN/CLOSE)",
    "runningState": "running state (IDLE/...)",
    "rubbishFullState": "waste bin full",
    "rubbishInplaceState": "waste bin installed",
    "garbageWarehouseState": "waste bin state",
    "warehouseSurplusGrain": "litter level",
    "surplusGrain": "litter level (mqtt short form)",
    "weight": "scale weight (cat)",
    "weightPercent": "scale %",
    "cleanState": "cleanliness",
    "filterState": "filter state",
    "matState": "mat state",
    "deodorizationStateOn": "odor control running",
    "deodorizationMode": "odor mode (SMART/PERIOD)",
    "actDeodorizationMode": "active odor trigger",
    "deodorizationModeSwitch": "auto odor on",
    "manualDeodorizationSwitch": "manual odor on",
    "deodorizationWindSpeed": "auto fan speed",
    "manualDeodorizationWindSpeed": "manual fan speed",
    "deodorizationTimerOffSwitch": "timed shut-off",
    "deodorizationTimerOffInterval": "shut-off minutes",
    "cleanMode": "clean mode (AUTO/PLAN)",
    "cleanModeEnable": "cleaning mode on",
    "autoDelaySec": "cleaning delay s",
    "avoidRepeatClean": "avoid repeated cleaning",
    "enableAdsorption": "waste cover assist",
    "lightSwitch": "indicator lights",
    "soundSwitch": "sound",
    "volume": "volume",
    "disableHardwareButton": "child lock",
    "enableSleepMode": "sleep mode",
    "sleepStartTime": "sleep start",
    "sleepEndTime": "sleep end",
    "enableAutoCleanInSleepMode": "clean in sleep",
    "enableDeodorizationInSleepMode": "odor in sleep",
    "cameraAgingType": "camera active hours 1/2",
    "cameraStartTime": "camera start",
    "cameraEndTime": "camera end",
    "enableFillLight": "fill light",
    "enableAudioRecording": "audio recording",
    "nightVisionMode": "night vision",
    "reidThreshold": "pet recognition threshold",
    "online": "online",
    "whetherInSleepMode": "in sleep mode",
    "weightState": "weight state",
    "barnDoorError": "door error",
    "deviceStoppedWorking": "device error",
    "exceptionMessage": "exception message",
    "vacuumState": "vacuum state",
    "vacuumMode": "vacuum mode",
    "key": "command key",
    "cmd": "command",
    "action": "exec action",
    "requestId": "request id",
}


def flatten(obj, pre=""):
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(flatten(v, f"{pre}{k}."))
    elif isinstance(obj, list):
        out[pre[:-1]] = f"[list:{len(obj)}]"
        for i, v in enumerate(obj[:2]):
            out.update(flatten(v, f"{pre}{i}."))
    else:
        out[pre[:-1]] = obj
    return out


def main(path):
    with open(path) as fh:
        recs = [json.loads(line) for line in fh if line.strip()]
    up = [r for r in recs if r["dir"] == "device->cloud"]
    down = [r for r in recs if r["dir"] == "cloud->device"]
    print(
        f"records: {len(recs)}  up(device->cloud): {len(up)}"
        f"  down(cloud->device): {len(down)}\n"
    )

    print("== topics ==")
    tt = defaultdict(lambda: defaultdict(int))
    for r in recs:
        tt[r["dir"]][r["topic"]] += 1
    for d, m in tt.items():
        for t, n in sorted(m.items()):
            print(f"  {d:14} x{n:<4} {t}")

    print("\n== device->cloud state fields (sample + changed?) ==")
    first, values = {}, defaultdict(set)
    for r in up:
        for k, v in flatten(
            r["payload"]
            if isinstance(r["payload"], (dict, list))
            else {"_": r["payload"]}
        ).items():
            first.setdefault(k, v)
            values[k].add(json.dumps(v, ensure_ascii=False))
    for k in sorted(first):
        changed = "CHANGED" if len(values[k]) > 1 else ""
        sem = SEMANTIC.get(k.split(".")[-1], "")
        vs = "" if not changed else "  values=" + ", ".join(sorted(values[k])[:6])
        sample = json.dumps(first[k], ensure_ascii=False)[:30]
        print(f"  {k:36} e.g. {sample:32} {changed:8} {sem}{vs}")

    print("\n== cloud->device commands (distinct payloads) ==")
    seen = {}
    for r in down:
        key = json.dumps(r["payload"], sort_keys=True, ensure_ascii=False)
        if key not in seen:
            seen[key] = r
            print(f"  [{r['hms']}] {r['topic']}")
            print(f"      {key[:300]}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "capture.jsonl")
