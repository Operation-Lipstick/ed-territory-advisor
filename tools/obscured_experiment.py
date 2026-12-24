"""Experiment (stand-alone plan, Step 3): can an obscured jump target be predicted before charging?

Hypothesis: the game drops a ship into a system on the side of the arrival star that faces the system it came
from, pointing at the star. Then a next system that lies straight on (small angle between the last jump's
direction and the next jump's) is behind the star, and the drive refuses to charge ("destination obscured").

Everything needed is in the files before charging: the previous system's StarPos, this one's, and the next hop
from NavRoute.json or FSDTarget. The ship's own position in the system is not in any file, which is why this
is an experiment.

What it reads (read-only):
  journals      every FSDJump (StarPos, time) and StartJump Hyperspace (the jump that followed), and the arrival
                star's AutoScan Radius
  pilot logs    %LOCALAPPDATA%\\EDPilot\\logs\\*.log lines that say a charge was refused as obscured, or that a
                target was clear, as labels

What it prints: for every arrival followed by a jump onward, the angle, the seconds from arrival to the next
jump starting, and any label; then the delay by angle band, and the labelled cases with their angles.

  python tools/obscured_experiment.py [--journals DIR] [--logs DIR] [--csv out.csv]
"""
from __future__ import annotations

import argparse
import calendar
import csv
import glob
import json
import math
import os
import re
import statistics
import time

JOURNALS = os.path.join(os.path.expanduser("~"), "Saved Games", "Frontier Developments", "Elite Dangerous")
LOGS = os.path.join(os.environ.get("LOCALAPPDATA", ""), "EDPilot", "logs")
BANDS = [(0, 10), (10, 20), (20, 35), (35, 60), (60, 90), (90, 180)]
LABEL = re.compile(r"sys=(?P<sys>.+?) fuel=.*?\t(?P<text>.*)$")


def ts(s: str) -> float:
    return calendar.timegm(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S"))


def angle(a, b, c) -> float | None:
    u = [b[i] - a[i] for i in range(3)]
    v = [c[i] - b[i] for i in range(3)]
    nu, nv = math.hypot(*u), math.hypot(*v)
    if nu < 1e-6 or nv < 1e-6:
        return None
    cos = sum(u[i] * v[i] for i in range(3)) / (nu * nv)
    return math.degrees(math.acos(max(-1.0, min(1.0, cos))))


def journal_jumps(folder: str) -> list[dict]:
    """Per commander, in time order: arrivals (FSDJump) with the hyperspace jump that followed."""
    rows: dict[str, list[dict]] = {}
    for path in sorted(glob.glob(os.path.join(folder, "Journal.*.log"))):
        cmdr = None
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                ev = e.get("event")
                if ev in ("Commander", "LoadGame"):
                    cmdr = e.get("Name") or e.get("Commander") or cmdr
                    continue
                if not cmdr:
                    continue
                L = rows.setdefault(cmdr, [])
                if ev == "FSDJump" and e.get("StarPos"):
                    L.append({"t": ts(e["timestamp"]), "sys": e.get("StarSystem"), "pos": e["StarPos"],
                              "file": os.path.basename(path), "start_next": None, "radius": None,
                              "star_class": None})
                elif ev == "StartJump" and e.get("JumpType") == "Hyperspace" and L and L[-1]["start_next"] is None:
                    L[-1]["start_next"] = ts(e["timestamp"])
                    L[-1]["next_class"] = e.get("StarClass")
                elif ev == "Scan" and L and e.get("DistanceFromArrivalLS") == 0 and e.get("Radius") and \
                        L[-1]["radius"] is None and e.get("StarSystem", L[-1]["sys"]) == L[-1]["sys"]:
                    L[-1]["radius"] = float(e["Radius"])
                    L[-1]["star_class"] = e.get("StarType")
                elif ev in ("Docked", "Touchdown", "SupercruiseExit") and L and L[-1]["start_next"] is None:
                    L[-1].setdefault("stopped", ev)
    out = []
    for cmdr, L in rows.items():
        for k in range(1, len(L) - 1):
            a, b, c = L[k - 1], L[k], L[k + 1]
            if not b["start_next"] or c["t"] - b["start_next"] > 120:
                continue   # the next arrival is not the jump that started here
            th = angle(a["pos"], b["pos"], c["pos"])
            if th is None:
                continue
            out.append({"cmdr": cmdr, "from": a["sys"], "sys": b["sys"], "to": c["sys"], "angle": round(th, 1),
                        "delay": round(b["start_next"] - b["t"], 1), "arrived": b["t"], "stopped": b.get("stopped"),
                        "radius_km": round(b["radius"] / 1000) if b["radius"] else None, "star": b.get("star_class"),
                        "ly": round(math.dist(b["pos"], c["pos"]), 2)})
    return out


def labels(folder: str) -> list[dict]:
    out = []
    for path in sorted(glob.glob(os.path.join(folder, "*.log"))):
        day = os.path.basename(path)[:10]
        if not re.match(r"\d{4}-\d{2}-\d{2}$", day):
            continue
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                m = LABEL.search(line.rstrip("\n"))
                if not m:
                    continue
                text = m.group("text")
                low = text.lower()
                if "unobscured" in low:
                    kind = "clear"
                elif "obscured" in low or "obstructed" in low:
                    kind = "obscured"
                elif "charge did not start" in low:
                    kind = "no charge"
                else:
                    continue
                hhmmss = line[:8]
                # Pilot logs are written in local time; the journal is UTC.
                local = time.mktime(time.strptime(f"{day} {hhmmss}", "%Y-%m-%d %H:%M:%S"))
                out.append({"t": local, "day": day, "time": hhmmss, "sys": m.group("sys"), "kind": kind,
                            "text": text[:160]})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--journals", default=JOURNALS)
    ap.add_argument("--logs", default=LOGS)
    ap.add_argument("--csv")
    a = ap.parse_args()
    jumps = journal_jumps(a.journals)
    labs = labels(a.logs)
    # A label belongs to the arrival in its system that came last before it.
    for lb in labs:
        best = None
        for j in jumps:
            if j["sys"] == lb["sys"] and j["arrived"] <= lb["t"] + 60 and (best is None or j["arrived"] > best["arrived"]):
                best = j
        lb["jump"] = best
        if best and lb["t"] - best["arrived"] < 6 * 3600:
            best.setdefault("labels", []).append(lb["kind"])

    print(f"{len(jumps)} arrivals followed by a jump onward, {len(labs)} labelled log lines\n")
    print("Delay from arrival to the next jump starting, by angle between the last jump and the next")
    print("  (small angle = next system straight on, behind the arrival star if the hypothesis holds)")
    print(f"  {'angle':>9}  {'jumps':>5}  {'median s':>8}  {'share over 60 s':>15}")
    for lo, hi in BANDS:
        d = [j["delay"] for j in jumps if lo <= j["angle"] < hi and not j.get("stopped")]
        if not d:
            print(f"  {lo:>3}-{hi:<3} deg  {0:>5}")
            continue
        over = sum(1 for x in d if x > 60) / len(d)
        print(f"  {lo:>3}-{hi:<3} deg  {len(d):>5}  {statistics.median(d):>8.1f}  {over:>15.0%}")
    print("\nLabelled cases (pilot logs)")
    for lb in labs:
        j = lb["jump"]
        where = (f"arrived from {j['from']}, next {j['to']}, angle {j['angle']} deg, {round(lb['t'] - j['arrived'])} s "
                 f"after arrival" if j else "no journal arrival found")
        print(f"  {lb['day']} {lb['time']}  {lb['kind']:<9} {lb['sys']}: {where}")
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=["cmdr", "from", "sys", "to", "angle", "delay", "ly", "star", "radius_km",
                                               "stopped", "labels"])
            w.writeheader()
            for j in jumps:
                w.writerow({k: (";".join(j.get(k) or []) if k == "labels" else j.get(k)) for k in w.fieldnames})
        print(f"\nRows written to {a.csv}")


if __name__ == "__main__":
    main()
