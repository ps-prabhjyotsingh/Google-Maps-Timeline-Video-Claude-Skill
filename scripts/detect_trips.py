#!/usr/bin/env python3
"""Read a Google Maps Timeline export and write an editable trip plan.

  python scripts/detect_trips.py Timeline.json --year 2026 --out work

Writes work/plan.json (names, dates, stops, colours: edit freely) and work/tracks.json
(the cleaned GPS routes, private). Handles the Android export (semanticSegments) and the
iPhone export (a plain list with "geo:" points).
"""
import argparse, bisect, json, math, re, sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

PALETTE = ["#FFD84D", "#5CCBFF", "#FF8AD0", "#FFF1C9", "#FF9838", "#B99BFF",
           "#FF5A4F", "#3FF0E0", "#D4FF3A", "#FF4DF0", "#6FEA7C", "#8FA8FF"]
NUM = re.compile(r"-?\d+(?:\.\d+)?")


def km(a, b):
    la, lo, lb, lp = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lb - la) / 2) ** 2 + math.cos(la) * math.cos(lb) * math.sin((lp - lo) / 2) ** 2
    return 12742 * math.asin(min(1, math.sqrt(h)))


def point(v):
    if isinstance(v, dict):
        v = v.get("latLng") or v.get("LatLng")
    n = NUM.findall(v or "")
    return (float(n[0]), float(n[1])) if len(n) >= 2 else None


def stamp(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


class Timeline:
    """Normalises both export formats to path points, visits, activities and local-time offsets."""

    def __init__(self, path):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(data, dict) and "semanticSegments" in data:
            segs = data["semanticSegments"]
        elif isinstance(data, list) and data and "startTime" in data[0]:
            segs = data
        else:
            sys.exit("This is not an on-device Timeline export. Export it on the phone: Android Settings > Location > "
                     "Location services > Timeline > Export; iPhone Google Maps > Settings > Export Timeline data.")
        self.home = None
        if isinstance(data, dict):
            for p in (data.get("userLocationProfile") or {}).get("frequentPlaces", []):
                if p.get("label") == "HOME":
                    self.home = point(p.get("placeLocation"))
        self.path, self.visits, self.acts, off = [], [], [], []
        for s in segs:
            try:
                a, b = stamp(s["startTime"]), stamp(s["endTime"])
            except (KeyError, ValueError):
                continue
            ta, tb = a.timestamp(), b.timestamp()
            for t, d, k in ((ta, a, "startTimeTimezoneUtcOffsetMinutes"), (tb, b, "endTimeTimezoneUtcOffsetMinutes")):
                if k in s:
                    off.append((t, s[k]))
                elif isinstance(data, list):
                    off.append((t, d.utcoffset().total_seconds() / 60))
            for p in s.get("timelinePath") or []:
                q = point(p.get("point"))
                t = stamp(p["time"]).timestamp() if "time" in p else ta + 60 * float(p.get("durationMinutesOffsetFromStartTime", 0))
                if q:
                    self.path.append((t, q))
            if "visit" in s:
                c = s["visit"].get("topCandidate", {})
                q = point(c.get("placeLocation"))
                if q and int(float(s["visit"].get("hierarchyLevel", 0))) == 0:
                    self.visits.append((ta, tb, q, (c.get("semanticType") or "").upper()))
            if "activity" in s:
                c = s["activity"]
                kind = (c.get("topCandidate", {}).get("type") or "").upper().replace(" ", "_")
                p, q = point(c.get("start")), point(c.get("end"))
                if p and q:
                    self.acts.append((ta, tb, p, q, kind))
        self.path.sort(); self.visits.sort(); self.acts.sort(); off.sort()
        self._ot, self._ov = [o[0] for o in off], [o[1] for o in off]

    def local(self, t, ending=False):
        """Local time from the nearest recorded offset: the one before, or the one after when a journey ends at t."""
        i = min(bisect.bisect_left(self._ot, t), len(self._ot) - 1) if ending else bisect.bisect_right(self._ot, t) - 1
        return datetime.fromtimestamp(t, timezone(timedelta(minutes=self._ov[max(i, 0)] if self._ov else 0)))

    def find_home(self, a, b):
        if self.home:
            return self.home
        labelled = [v for v in self.visits if v[3] in ("HOME", "INFERRED_HOME") and a <= v[0] <= b]
        nights = defaultdict(float)
        for ta, tb, q, _ in labelled or [v for v in self.visits if a <= v[0] <= b]:
            nights[(round(q[0], 3), round(q[1], 3))] += min(tb - ta, 86400)
        if not nights:
            sys.exit("No visits in this year, so home cannot be found. Pass --home LAT,LON.")
        return max(nights, key=nights.get)

    def points(self, a, b):
        """GPS path plus flight ends; visits and activity ends only fill stretches with no GPS path."""
        pts = [(t, q, 0) for t, q in self.path if a <= t <= b]
        times = [p[0] for p in pts]

        def gap(t):
            i = bisect.bisect_left(times, t)
            return not times or ((i == 0 or t - times[i - 1] > 7200) and (i == len(times) or times[i] - t > 7200))
        for ta, tb, p, q, kind in self.acts:
            for t, x in ((ta, p), (tb, q)):
                if a <= t <= b and (kind == "FLYING" or gap(t)):
                    pts.append((t, x, 1))
        for ta, tb, q, _ in self.visits:
            if a <= ta <= b and gap(ta):
                pts.append((ta, q, 1))
        return despike(sorted(pts, key=lambda p: p[0]))


def despike(q):
    """Drop out-and-back jumps no vehicle could make: mis-filed segment ends and GPS glitches."""
    out = []
    for p in q:
        out.append(p)
        while len(out) >= 3:
            (t0, u, _), (t1, v, est), (t2, w, _) = out[-3:]
            d1, d2, d0 = km(u, v), km(v, w), km(u, w)
            v1, v2 = d1 / max((t1 - t0) / 3600, 1 / 60), d2 / max((t2 - t1) / 3600, 1 / 60)
            there_and_back = d1 > 3 and d2 > 3 and d0 < .4 * (d1 + d2) and max(v1, v2) > 250
            if there_and_back or (est and d1 > 20 and v1 > 1300) or (est and d2 > 20 and v2 > 1300):
                del out[-2]
            else:
                break
    return out


class Places:
    def __init__(self):
        import geonamescache
        g = geonamescache.GeonamesCache(min_city_population=500)
        self.grid = defaultdict(list)
        for c in g.get_cities().values():
            self.grid[(round(c["latitude"]), round(c["longitude"]))].append(
                (c["latitude"], c["longitude"], c["name"], c["population"], c["countrycode"]))
        self.countries = {k: v["name"] for k, v in g.get_countries().items()}

    def near(self, p, reach=45):
        """Best-known place near a point: size counts, distance counts more."""
        best = None
        for i in range(-1, 2):
            for j in range(-1, 2):
                for c in self.grid.get((round(p[0]) + i, round(p[1]) + j), ()):
                    d = km(p, c)
                    if d <= reach:
                        s = max(c[3], 300) ** .4 / (d + 4)
                        if best is None or s > best[0]:
                            best = (s, c, d)
        if not best:
            return dict(label=f"{p[0]:.1f}, {p[1]:.1f}", country="", city=p, off_km=None)
        c = best[1]
        return dict(label=c[2], country=self.countries.get(c[4], c[4]), city=(c[0], c[1]), off_km=round(best[2]))


def dates(a, b):
    if b.hour < 4 and b - a > timedelta(hours=5):  # home just after midnight still reads as the day before
        b -= timedelta(hours=b.hour + 1)
    f = lambda d: f"{d:%b} {d.day}"
    if a.date() == b.date():
        return f(a)
    return f"{f(a)} – {b.day}" if a.month == b.month else f"{f(a)} – {f(b)}"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("timeline")
    ap.add_argument("--year", type=int, required=True)
    ap.add_argument("--out", default="work")
    ap.add_argument("--min-km", type=float, default=80, help="a trip reaches at least this far from home (default 80)")
    ap.add_argument("--home", help="LAT,LON if the detected home is wrong, for example after a move")
    ap.add_argument("--home-radius", type=float, default=15, help="km around home drawn as the city centre (default 15)")
    a = ap.parse_args()
    tl, places = Timeline(a.timeline), Places()
    lo = datetime(a.year, 1, 1, tzinfo=timezone.utc).timestamp() - 14 * 3600
    hi = datetime(a.year + 1, 1, 1, tzinfo=timezone.utc).timestamp() + 14 * 3600
    home = tuple(map(float, a.home.split(","))) if a.home else tl.find_home(lo, hi)
    pts = [p for p in tl.points(lo, hi) if tl.local(p[0]).year == a.year]
    if len(pts) < 2:
        sys.exit(f"No location points in {a.year}.")
    hp = places.near(home)
    centre = tuple(round(x, 3) for x in hp["city"])  # the city, never the address, is what gets written and drawn
    R = max(a.home_radius, 1)

    # excursions: from the last point near home to the next one near home
    spans, start = [], None
    for i, (t, p, _) in enumerate(pts):
        away = km(home, p) > R
        if away and start is None:
            start = max(i - 1, 0)
        elif not away and start is not None:
            spans.append((start, i)); start = None
    if start is not None:
        spans.append((start, len(pts) - 1))
    trips, tracks, near = [], [], []
    for i, j in spans:
        far = max(km(home, p[1]) for p in pts[i:j + 1])
        if far < a.min_km:
            if far > .6 * a.min_km:
                near.append((dates(tl.local(pts[i][0]), tl.local(pts[j][0], True)), round(far)))
            continue
        tr = []
        for t, p, _ in pts[i:j + 1]:
            p = centre if km(home, p) <= R else p
            if not tr or km(tr[-1][1:], p) > .25:  # ignore jitter while standing still
                tr.append((t, *p))
        dist = sum(km(u[1:], v[1:]) for u, v in zip(tr, tr[1:]))
        ta, tb = pts[i][0], pts[j][0]
        # stops: visits grouped by the place they belong to
        groups = {}
        flights = [x for x in tl.acts if x[4] == "FLYING"]
        for va, vb, q, _ in tl.visits:
            s, e = max(va, ta), min(vb, tb)
            if e - s < 1800 or km(home, q) <= max(R, 30):
                continue
            n = places.near(q)
            g = groups.setdefault((n["label"], n["country"]), dict(n, h=0, first=s, pts=[], last=e))
            g["h"] += (e - s) / 3600; g["last"] = e; g["pts"].append((e - s, q))
            if g.setdefault("stays", []) and s - g["stays"][-1][1] < 6 * 3600:
                g["stays"][-1][1] = e
            else:
                g["stays"].append([s, e])
        stops = []
        for g in groups.values():
            q = max(g["pts"])[1]
            # a layover: every time there, a flight in shortly before and a flight out shortly after
            layover = all(y - x < 14 * 3600 and any(abs(f[1] - x) < 3 * 3600 for f in flights)
                          and any(abs(f[0] - y) < 3 * 3600 for f in flights) for x, y in g["stays"])
            stops.append(dict(label=g["label"], country=g["country"], lat=round(q[0], 2), lon=round(q[1], 2),
                              hours=round(g["h"], 1), first=g["first"], name_is_km_away=g["off_km"],
                              layover=layover))
        ends = [q for f in flights if ta <= f[1] and f[0] <= tb for q in (f[2], f[3])]
        real = [s for s in stops if not s["layover"]]
        ground = [s for s in real if s["hours"] >= 12 or all(km(q, (s["lat"], s["lon"])) > 8 for q in ends)]
        real = ground or real  # waiting at an airport is not a stop
        rank = sorted(real, key=lambda s: -s["hours"])
        long_trip = tb - ta > 36 * 3600
        keep = [s for s in rank if s["hours"] >= (5 if long_trip else 1)][:7] or rank[:1]
        if real:
            f = max(real, key=lambda s: km(home, (s["lat"], s["lon"])))
            if f not in keep and km(home, (f["lat"], f["lon"])) > .9 * far:
                keep.append(f)
        else:
            p = max(tr, key=lambda p: km(home, p[1:])); n = places.near(p[1:])
            keep = [dict(label=n["label"], country=n["country"], lat=round(p[1], 2), lon=round(p[2], 2), hours=0,
                         first=p[0], name_is_km_away=n["off_km"], layover=False)]
        main_stop = keep[0]
        abroad = list(dict.fromkeys(s["country"] for s in sorted(keep, key=lambda s: s["first"])
                                    if s["country"] and s["country"] != hp["country"] and s["hours"] >= 10))
        name = " & ".join(abroad[:2]) if abroad else main_stop["label"]
        for n, s in enumerate(keep):
            s["minor"] = n >= 2  # minor labels hide when the camera is far out
        keep += [s for s in stops if s["layover"] and s["hours"] >= 2]
        keep.sort(key=lambda s: s.pop("first"))
        trips.append(dict(name=name, dates=dates(tl.local(ta), tl.local(tb, True)), km=round(dist), max_km_from_home=round(far),
                          days=(tl.local(tb, True).date() - tl.local(ta).date()).days + 1, color=PALETTE[len(trips) % len(PALETTE)],
                          starts_away=km(home, pts[i][1]) > R, ends_away=km(home, pts[j][1]) > R, stops=keep))
        tracks.append([[round(t), round(x, 5), round(y, 5)] for t, x, y in tr])
    if not trips:
        sys.exit(f"No trips reached {a.min_km:.0f} km from home in {a.year}. Try a smaller --min-km.")
    seen = Counter()
    for t in trips:
        seen[t["name"]] += 1
        if seen[t["name"]] > 1:
            t["name"] += ", again" if seen[t["name"]] == 2 else f" #{seen[t['name']]}"
    countries = list(dict.fromkeys(s["country"] for t in trips for s in t["stops"] if s["country"] and not s["layover"]))
    total = sum(t["km"] for t in trips)
    nt, nc = len(trips), len(countries)
    summary = [f"{nt} trip{'s' * (nt != 1)}" + (f" · {nc} countries" if nc > 1 else "")]
    if total > 20000:
        summary.append(f"{total / 40075:.1f}× around the Earth")
    plan = dict(year=a.year, title=["Everywhere", f"I went in {{{a.year}}}"], end_title=f"My {a.year}", summary=summary,
                seconds=28, units="km", home=dict(label=hp["label"], lat=centre[0], lon=centre[1]), countries=countries, trips=trips)
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    (out / "plan.json").write_text(json.dumps(plan, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / "tracks.json").write_text(json.dumps(tracks))
    print(f"Home drawn as {hp['label']} (points within {R:.0f} km of home are moved to the city centre)")
    for n, t in enumerate(trips, 1):
        flag = " [already away on Jan 1]" if t["starts_away"] else " [not home yet at the end of the data]" if t["ends_away"] else ""
        print(f"{n:>2}. {t['name']} | {t['dates']} | {t['km']:,} km{flag}")
        for s in t["stops"]:
            o = s["name_is_km_away"]
            print(f"      {s['label']}, {s['country']} ({s['lat']}, {s['lon']}) {s['hours']} h"
                  + (" layover" if s["layover"] else "") + (f"  <- check name: {o} km from that town" if o is None or o >= 8 else ""))
    print(f"Total {total:,} km. {' | '.join(summary)}")
    if near:
        print(f"Left out, under {a.min_km:.0f} km from home:", ", ".join(f"{d} ({k} km)" for d, k in near))
    print("Edit", out / "plan.json", "then run render.py")


if __name__ == "__main__":
    main()
