"""Read the driver's advertised AP limits. Scans are explicit and aggregate-only."""
from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

import psutil

from app.core import network_config as nc
from app.core import wifi

CHANNELS = {"2.4": (1, 6, 11), "5": (36, 40, 44, 48, 149, 153, 157, 161, 165)}


def iw(*args, timeout=4):
    try:
        proc = nc.host_run(["iw", *args], timeout=timeout)
        return proc.stdout if not proc.returncode else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def simultaneous(text):
    """Both limits must come from the SAME valid combination, not different rows."""
    block = text.partition("valid interface combinations:")[2]
    for row in re.split(r"(?m)^\s*\*\s+(?=#\{)", block)[1:]:
        total = re.search(r"total\s*<=\s*(\d+)", row)
        channels = re.search(r"#channels\s*<=\s*(\d+)", row)
        aps = [int(n) for types, n in re.findall(r"#\{([^}]+)}\s*<=\s*(\d+)", row)
               if "AP" in (v.strip() for v in types.split(","))]
        if total and channels and min(int(total[1]), int(channels[1]), max(aps, default=0)) >= 2:
            return True
    return False


def channels_for(text):
    result = {"2.4": [], "5": []}
    if not re.search(r"(?m)^\s*\*\s+AP\s*$", text):
        return result
    for mhz, ch, flags in re.findall(r"(\d+)(?:\.0+)? MHz \[(\d+)](.*)", text):
        if re.search(r"disabled|no IR|passive scan|radar|no 20MHz", flags, re.I):
            continue
        band = "2.4" if 2400 <= int(mhz) < 2500 else "5" if 5000 <= int(mhz) < 5900 else None
        if band and int(ch) in CHANNELS[band]:
            result[band].append(int(ch))
    return result


def product(name):
    try:
        result = nc.host_run(["nmcli", "-g", "GENERAL.PRODUCT", "device", "show", name], timeout=3)
        if not result.returncode:
            return result.stdout.strip()[:96] or None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return None


def radios_for(ports, wan=""):
    radios = []
    wan_phy = nc._phy_for(wan) if wan else None
    for name in ports:
        if not wifi._IFACE_RE.fullmatch(name) or name.startswith("-") or name == wan:
            continue
        phy = nc._phy_for(name)
        if not phy or phy == wan_phy or not re.fullmatch(r"phy\d+", phy):
            continue
        text = iw("phy", phy, "info") or ""
        driver = (Path("/sys/class/net") / name / "device/driver").resolve().name
        radios.append(dict(name=name, phy=phy, driver=driver if driver != "driver" else None,
                           channels=channels_for(text), concurrent=simultaneous(text)))
    return radios


def pair(radios):
    for low in radios:
        for high in radios:
            if not (low["channels"]["2.4"] and high["channels"]["5"]):
                continue
            if low["phy"] != high["phy"] or (len(radios) == 1 and low["concurrent"]):
                return low, high
    return None


def dual_plan(ports, wan, channel, channel5):
    radios = radios_for(ports, wan)
    match = pair(radios)
    if not match or len(radios) != len(ports):
        raise wifi.WifiConfigError("Dual band requires two APs on different channels. Check LAN radios.")
    low, high = match
    def choose(band, radio, value):
        allowed = radio["channels"][band]
        if value and value not in allowed:
            raise wifi.WifiConfigError(f"Channel {value} is unavailable on {radio['name']}")
        return value or (wifi._AUTO_CHANNEL[band] if wifi._AUTO_CHANNEL[band] in allowed else allowed[0])
    return low["name"], high["name"], choose("2.4", low, channel), choose("5", high, channel5)


def survey(text):
    counters = {}
    for entry in text.split("Survey data from"):
        freq = re.search(r"frequency:\s+(\d+)", entry)
        active = re.search(r"channel active time:\s+(\d+)", entry)
        busy = re.search(r"channel busy time:\s+(\d+)", entry)
        if freq and active and busy:
            counters[int(freq[1])] = (int(active[1]), int(busy[1]))
    return counters


def load_percent(before, after, freq):
    if freq not in before or freq not in after:
        return None
    elapsed, busy = (end - start for start, end in zip(before[freq], after[freq]))
    if elapsed < 50 or not 0 <= busy <= elapsed:
        return None
    return round(busy * 100 / elapsed)


def neighbours(text):
    # Discard BSSIDs, SSIDs and addresses before leaving this function.
    seen = []
    for entry in re.split(r"(?m)^BSS ", text)[1:]:
        freq = re.search(r"(?m)^\s*freq:\s+(\d+)", entry)
        power = re.search(r"(?m)^\s*signal:\s+(-?\d+)", entry)
        age = re.search(r"last seen:\s+(\d+) ms ago", entry)
        if freq and (not age or int(age[1]) < 30000):
            seen.append((int(freq[1]), int(power[1]) if power else -80))
    return seen


def rank(band, channels, seen, before, after, current):
    rows = []
    for channel in channels:
        freq = (2407 if band == "2.4" else 5000) + channel * 5
        nearby = [(abs(f - freq), power) for f, power in seen if abs(f - freq) < 20]
        score = sum((20 - gap) * (4 if power >= -65 else 2 if power >= -78 else 1)
                    for gap, power in nearby)
        rows.append(dict(channel=channel, busy=load_percent(before, after, freq),
                         count=len(nearby), score=score))
    complete = len(rows) > 1 and all(r["busy"] is not None for r in rows)
    # Never rank a missing utilization sample as 0%. Compare like with like.
    def cost(row):
        return row["busy"] if complete else row["score"]
    choice = None
    if len({cost(row) for row in rows}) > 1:
        choice = min(rows, key=lambda row: (cost(row), row["channel"] != current))["channel"]
    return dict(band=band, rows=rows, recommended=choice,
                basis=("busy" if complete else "neighbours") if choice else None)


def link_status(name):
    info = iw("dev", name, "info") or ""
    channel = re.search(r"channel (\d+) \((\d+) MHz\)", info)
    width = re.search(r"width:\s*(\d+) MHz", info)
    station = iw("dev", name, "station", "dump")
    return dict(name=name, channel=int(channel[1]) if channel else None, width=int(width[1]) if width else None,
                ap=bool(re.search(r"(?m)^\s*type AP\s*$", info)),
                clients=len(re.findall(r"(?m)^Station ", station)) if station is not None else None)


def measure(radio, scan):
    name = radio["name"]
    link = link_status(name)
    before = survey(iw("dev", name, "survey", "dump") or "")
    raw = iw("dev", name, "scan", "passive", timeout=15) if scan else None
    seen = neighbours(raw or "")
    time.sleep(0.65)
    after = survey(iw("dev", name, "survey", "dump") or "")
    current = link["channel"]
    return dict(**link,
                scan="complete" if raw is not None else "unavailable" if scan else "off",
                bands=[rank(b, opts, seen, before, after, current)
                       for b, opts in radio["channels"].items() if opts])


def inspect(ports, wan, *, analyze=False, scan=False):
    radios = radios_for(ports, wan)
    for radio in radios:
        radio["model"] = product(radio["name"])
    match = pair(radios)
    result = {"radios": radios, "dual": [r["name"] for r in match] if match else None}
    if analyze:
        mem = psutil.virtual_memory()
        result["resources"] = dict(cores=psutil.cpu_count(), cpu=psutil.cpu_percent(interval=0.25),
                                   free=mem.available // 1048576, total=mem.total // 1048576)
        result["measurements"] = [measure(r, scan) for r in radios]
        if match and match[0] == match[1] and nc._phy_for(wifi.SECOND_AP) == match[0]["phy"]:
            second = link_status(wifi.SECOND_AP)
            if second["ap"]:
                result["measurements"].append(dict(**second, scan="off", bands=[]))
    return result
