#!/usr/bin/env python3
"""Write an invented Timeline export: someone in Lisbon with five trips in 2026. No real person's data.

  python tests/make_sample.py sample/Timeline.json            Android format
  python tests/make_sample.py sample/Timeline.json --iphone   iPhone format
"""
import argparse, json, math, random
from datetime import datetime, timedelta, timezone
from pathlib import Path

HOME = (38.722, -9.139)
# when, [(how, to lat, lon, hours travelling, hours staying)]
TRIPS = [
    ("2026-02-13T08:00", [("drive", 41.150, -8.610, 3.2, 40), ("drive", 41.550, -8.420, .8, 5), ("drive", *HOME, 4, 0)]),
    ("2026-04-03T07:00", [("drive", 38.774, -9.134, .5, 2), ("fly", 40.641, -73.778, 8, 1), ("drive", 40.750, -73.990, 1, 70),
                          ("drive", 42.360, -71.058, 4.5, 48), ("drive", 42.365, -71.010, .4, 2), ("fly", 38.774, -9.134, 6.8, .6), ("drive", *HOME, .4, 0)]),
    ("2026-06-20T09:00", [("drive", 37.085, -8.670, 3, 30), ("drive", 37.017, -7.935, 1.1, 22), ("drive", *HOME, 3, 0)]),
    ("2026-08-08T09:00", [("drive", 38.774, -9.134, .5, 2), ("fly", 31.606, -8.036, 1.6, .8), ("drive", 31.626, -7.989, .4, 60),
                          ("drive", 31.513, -9.770, 2.8, 26), ("drive", 31.606, -8.036, 2.8, 2), ("fly", 38.774, -9.134, 1.6, .5), ("drive", *HOME, .4, 0)]),
    ("2026-10-10T06:00", [("drive", 38.774, -9.134, .5, 2), ("fly", 50.033, 8.570, 3, 3), ("fly", 35.550, 139.780, 13, 1), ("drive", 35.690, 139.700, .7, 72),
                          ("drive", 35.011, 135.768, 3.5, 60), ("drive", 34.394, 132.455, 2.5, 26), ("drive", 34.436, 135.244, 3, 3),
                          ("fly", 50.033, 8.570, 14, 3), ("fly", 38.774, -9.134, 3, .5), ("drive", *HOME, .4, 0)]),
]


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("out"); ap.add_argument("--iphone", action="store_true")
    a = ap.parse_args(); rnd = random.Random(7); segs = []
    iso = lambda t: t.isoformat(timespec="milliseconds")
    pt = lambda p: f"geo:{p[0]:.6f},{p[1]:.6f}" if a.iphone else f"{p[0]:.7f}°, {p[1]:.7f}°"

    def path(t0, t1, pts):
        rows = [dict(point=pt(p), durationMinutesOffsetFromStartTime=str(round((t - t0).total_seconds() / 60))) if a.iphone
                else dict(point=pt(p), time=iso(t)) for t, p in pts]
        segs.append(dict(startTime=iso(t0), endTime=iso(t1), timelinePath=rows))

    def visit(t0, t1, p, kind="UNKNOWN"):
        c = dict(placeLocation=pt(p) if a.iphone else dict(latLng=pt(p)), semanticType=kind.title() if a.iphone else kind)
        segs.append(dict(startTime=iso(t0), endTime=iso(t1), visit=dict(hierarchyLevel="0" if a.iphone else 0, topCandidate=c)))
        path(t0, t1, [(t0, p)])
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for start, moves in TRIPS:
        t = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
        while now + timedelta(hours=20) < t:  # ordinary days at home
            visit(now, now + timedelta(hours=20), HOME, "HOME"); now += timedelta(days=1)
        p = HOME
        for how, la, lo, hrs, stay in moves:
            q, t1 = (la, lo), t + timedelta(hours=hrs)
            kind = "FLYING" if how == "fly" else "IN_PASSENGER_VEHICLE"
            kind = kind.lower().replace("_", " ") if a.iphone else kind
            wrap = pt if a.iphone else (lambda p: dict(latLng=pt(p)))
            segs.append(dict(startTime=iso(t), endTime=iso(t1), activity=dict(start=wrap(p), end=wrap(q), topCandidate=dict(type=kind))))
            if how == "drive":  # a gently wandering road
                n = max(3, int(hrs * 14)); side = rnd.uniform(-.12, .12); w = rnd.uniform(2, 4)
                road = []
                for i in range(n + 1):
                    f = i / n; b = side * math.sin(math.pi * f) + .025 * math.sin(math.pi * f) * math.sin(w * 6 * f)
                    road.append((t + (t1 - t) * f, (p[0] + (q[0] - p[0]) * f - b * (q[1] - p[1]), p[1] + (q[1] - p[1]) * f + b * (q[0] - p[0]))))
                path(t, t1, road)
            p, t = q, t1
            if stay:
                visit(t, t + timedelta(hours=stay), p); t += timedelta(hours=stay)
        now = t
    while now.year == 2026:
        visit(now, now + timedelta(hours=20), HOME, "HOME"); now += timedelta(days=1)
    segs.sort(key=lambda s: s["startTime"])
    out = Path(a.out); out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(segs if a.iphone else dict(semanticSegments=segs, rawSignals=[])), encoding="utf-8")
    print("Wrote", out)


if __name__ == "__main__":
    main()
