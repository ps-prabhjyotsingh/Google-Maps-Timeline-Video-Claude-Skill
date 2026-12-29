#!/usr/bin/env python3
"""Render the travel animation from work/plan.json and work/tracks.json.

  python scripts/render.py --work work --preview            contact sheet, about a minute
  python scripts/render.py --work work --at 12.5 20         single full-size frames
  python scripts/render.py --work work --out output/my-year.mp4
"""
import argparse, json, math, os, re, shutil, subprocess, sys
from collections import OrderedDict
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, features
from scipy.interpolate import PchipInterpolator

sys.path.insert(0, str(Path(__file__).parent))
import setup_assets as assets

cv2.setNumThreads(1)
W, H, FPS = 1080, 1920, 30
CX, CY = 540, 1130            # the camera centre sits below the heading
SAFE = (45, 1035, 630, 1780)  # where the moving dot has to stay: x0, x1, y0, y1
ER = 6371.0
MAXW = 14000                  # km across the frame when the whole globe shows
INTRO, OUTRO = 1.5, 3.4


def vec(lat, lon):
    la, lo = np.radians(lat), np.radians(lon)
    return np.stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)], -1)


def unit(v):
    return v / np.linalg.norm(v)


def arc(u, v):
    return math.acos(max(-1, min(1, float(u @ v)))) * ER


def ease(x):
    x = min(max(x, 0), 1)
    return x * x * (3 - 2 * x)


def basis(c):
    lo = math.atan2(c[1], c[0]); la = math.asin(max(-1, min(1, c[2])))
    return c, np.array([-math.sin(lo), math.cos(lo), 0]), \
        np.array([-math.sin(la) * math.cos(lo), -math.sin(la) * math.sin(lo), math.cos(la)])


def project(V, B, R):
    c, e, n = B
    return np.stack([CX + (V @ e) * R, CY - (V @ n) * R], -1), V @ c


# ------------------------------------------------------------------ routes, pacing, camera
class Trip:
    def __init__(self, info, track):
        self.info, t = info, np.array(track, float)
        v = vec(t[:, 1], t[:, 2])
        hop = np.array([arc(v[i - 1], v[i]) for i in range(1, len(v))])
        dt = np.maximum(np.diff(t[:, 0]) / 3600, 1 / 60)
        V, T, D, at = [v[0]], [t[0, 0]], [0.0], [0]  # at: index of every original point in the dense route
        for k, w in enumerate(hop, 1):
            n, a = max(1, int(w / 25)), w / ER
            for j in range(1, n + 1):  # long hops follow the great circle
                f = j / n
                V.append(v[k] if n == 1 else (math.sin((1 - f) * a) * v[k - 1] + math.sin(f * a) * v[k]) / math.sin(a))
                T.append(t[k - 1, 0] + f * (t[k, 0] - t[k - 1, 0])); D.append(D[-1] + w / n)
            at.append(len(V) - 1)
        self.V, self.T, self.D = np.array(V), np.array(T), np.array(D)
        # long legs: fast hops chained together, 400 km or more
        fast = [k for k in range(len(hop)) if (hop[k] > 30 and hop[k] / dt[k] > 250) or hop[k] > 250]
        legs = []
        for k in fast:
            if legs and t[k, 0] - t[legs[-1][1], 0] < 2400:
                legs[-1][1] = k + 1
            else:
                legs.append([k, k + 1])
        self.legs = [(at[a], at[b]) for a, b in legs if self.D[at[b]] - self.D[at[a]] > 400]

    def head(self, t):
        x = self.t0 + min(max(t - self.t0, 0), self.move)
        if len(self.legs):
            return float(self.f(x))
        u = (x - self.t0) / self.move
        return self.D[-1] * (.5 * u * u * (3 - 2 * u) + .5 * u)

    def pos(self, d):
        n = int(np.searchsorted(self.D, d, "right"))
        if n >= len(self.D):
            return self.V[-1], len(self.D)
        f = (d - self.D[n - 1]) / (self.D[n] - self.D[n - 1] + 1e-9)
        return unit(self.V[n - 1] * (1 - f) + self.V[n] * f), n


def frame_box(V, floor, pad=1.42):
    """Centre and width in km that fit a set of points into the open part of the frame."""
    c = unit(V.mean(0))
    for _ in range(3):
        _, e, n = basis(c)
        x, y = V @ e, V @ n
        c = unit(c + e * (x.max() + x.min()) / 2 + n * (y.max() + y.min()) / 2)
    _, e, n = basis(c)
    span = max(np.ptp(V @ e), np.ptp(V @ n)) * ER
    return c, min(max(span * pad, floor), MAXW)


class Film:
    def __init__(self, work, seconds=None):
        self.plan = p = json.loads((Path(work) / "plan.json").read_text(encoding="utf-8"))
        tracks = json.loads((Path(work) / "tracks.json").read_text())
        info = p["trips"]
        ids = [t.get("track", i) for i, t in enumerate(info)]  # "track" is only needed after deleting or reordering trips
        if len(info) != len(tracks) and not all("track" in t for t in info):
            sys.exit('Trips were removed from plan.json: give every remaining trip "track": N, its original position counting from 0.')
        self.trips = [Trip(t, tracks[k]) for t, k in zip(info, ids)]
        self.dur = float(seconds or p.get("seconds", 28))
        self.home = vec(p["home"]["lat"], p["home"]["lon"])
        self.per_km = .621371 if p.get("units") == "mi" else 1.0
        self.cum = np.concatenate([[0], np.cumsum([t.D[-1] for t in self.trips])])
        self._pace(); self._camera(); self._labels()

    def _home(self, v, r=30):
        return arc(v, self.home) < r

    def _pace(self):
        want = []
        for t in self.trips:
            t.home0, t.home1 = self._home(t.V[0]), self._home(t.V[-1])
            t.parts = []  # (kind, first index, last index, seconds)
            if not t.legs:
                t.parts.append(["area", 0, len(t.V) - 1, .95 + .35 * math.log10(max(t.D[-1], 150) / 150)])
            else:
                edges = [0] + [x for l in t.legs for x in l] + [len(t.V) - 1]
                for k in range(0, len(edges), 2):
                    a, b = edges[k], edges[k + 1]
                    dist, hrs = t.D[b] - t.D[a], (t.T[b] - t.T[a]) / 3600
                    seg = t.V[a:b + 1]
                    if k == 0 and t.home0 and dist < 400:
                        part = ["home", a, b, .12]
                    elif k == len(edges) - 2 and t.home1 and dist < 400:
                        part = ["home", a, b, .4]
                    elif hrs < 14 and dist < 150 and 0 < k < len(edges) - 2:
                        part = ["layover", a, b, .12]
                    else:
                        near = sum(1 for s in t.info["stops"] if (np.arccos(np.clip(seg @ vec(s["lat"], s["lon"]), -1, 1)) * ER).min() < 15)
                        part = ["area", a, b, min(.55 + .22 * near + .12 * math.log10(1 + dist / 50), 1.7)]
                    t.parts.append(part)
                    if k + 2 < len(edges):
                        leg = t.D[edges[k + 2]] - t.D[b]
                        t.parts.append(["leg", b, edges[k + 2], .32 + .13 * (leg / 1000) ** .6])
            want.append(float(t.info.get("seconds") or sum(x[3] for x in t.parts)))
        room = self.dur - INTRO - OUTRO
        fixed = sum(w for w, t in zip(want, self.trips) if t.info.get("seconds"))
        free = sum(want) - fixed
        scale = (room - fixed) / free if free else 1
        if scale <= 0:
            sys.exit("The trips' own seconds add up to more than the video length.")
        self.scale = scale
        x = INTRO
        for w, t in zip(want, self.trips):
            t.t0 = x; t.len = w * (1 if t.info.get("seconds") else scale); x += t.len; t.t1 = x
            k = t.len / sum(a[3] for a in t.parts)
            ts, ds, c = [t.t0], [0.0], t.t0
            for a in t.parts:
                a.append(c); c += a[3] * k; a.append(c)
                last = a is t.parts[-1]
                ts.append(c - (.6 * a[3] * k if last and a[0] == "home" else .12 if last else 0)); ds.append(t.D[a[2]])
            ts, ds = np.maximum.accumulate(np.array(ts) + np.arange(len(ts)) * 1e-4), np.maximum.accumulate(ds)
            t.f = PchipInterpolator(ts, ds)
            t.move = ts[-1] - t.t0 if t.legs else t.len * .88
        self.end = x

    def _camera(self):
        K = []
        for t in self.trips:
            for kind, a, b, _, x0, x1 in t.parts:
                seg = t.V[a:b + 1]; L = x1 - x0
                if kind == "area":
                    c, w = frame_box(seg, 420)
                    if not t.legs:
                        K += [(x0 + min(.4, .3 * L), c, w * 1.03), (x1 - .1, c, w)]
                    else:
                        w = max(w, 700)
                        K += [(x0 + .12 * L, c, w * 1.1), (x1 - .15 * L, c, w)]
                elif kind == "leg":
                    m = t.pos((t.D[a] + t.D[b]) / 2)[0]
                    K.append(((x0 + x1) / 2, m, min(max(1.3 * arc(t.V[a], t.V[b]), 1500), MAXW)))
                elif kind == "home":
                    K.append(((x0 + x1) / 2, self.home, 2400))
        first = K[0]
        la, lo = math.degrees(math.asin(first[1][2])), math.degrees(math.atan2(first[1][1], first[1][0]))
        K = [(0, vec(max(-50, min(55, la + 8)), lo - 16), MAXW), (.5, vec(max(-50, min(55, la + 6)), lo - 9), MAXW * .88)] + \
            [(max(first[0], INTRO + .05), first[1], first[2])] + K[1:]
        # closing view: the angle that shows every route at once
        P = np.vstack([t.V[::max(1, len(t.V) // 400)] for t in self.trips] + [self.home[None]])
        c, w = frame_box(P, 700, 1.3)
        reach = math.degrees(np.arccos(np.clip(P @ c, -1, 1)).max())
        if reach > 30:
            grid = [(math.degrees(math.acos(max(-1, min(1, float((P @ vec(a, b)).min()))))), a, b) for a in range(-60, 77, 4) for b in range(-180, 180, 6)]
            _, a, b = min(grid)
            turn = 10 if min(grid)[0] < 75 else 45  # too spread out for one side of the globe: keep turning
            self.final = [(vec(a, b - turn), MAXW), (vec(a, b + turn), MAXW * .97)]
        else:
            self.final = [(c, w * 1.04), (c, w)]
        K += [(self.end + 1.25, *self.final[0]), (self.dur, *self.final[1])]
        K.sort(key=lambda k: k[0])
        out = [K[0]]
        for k in K[1:]:
            if k[0] - out[-1][0] > .06:
                out.append(k)
        self.keys = out
        for _ in range(60):  # wherever the dot leaves the frame, pull the camera toward it and out a little
            self._fit()
            bad = self._offscreen()
            if not bad:
                break
            t = bad[len(bad) // 2]
            c, w = self.cam(t)
            tr = self.trips[self.index(t)]
            h = tr.pos(tr.head(t))[0]
            new = (t, unit(c * .5 + h * .5), min(w * 1.12, MAXW))
            near = min(range(len(self.keys)), key=lambda i: abs(self.keys[i][0] - t))
            if abs(self.keys[near][0] - t) < .16:
                self.keys[near] = (self.keys[near][0], *new[1:])
            else:
                self.keys = sorted(self.keys + [new], key=lambda k: k[0])
        self._fit()
        self.lost = len(self._offscreen())

    def _fit(self):
        x = np.array([k[0] for k in self.keys])
        self._cv = PchipInterpolator(x, np.array([k[1] for k in self.keys]))
        self._cw = PchipInterpolator(x, np.log([k[2] for k in self.keys]))

    def cam(self, t):
        return unit(self._cv(t)), math.exp(float(self._cw(t)))

    def index(self, t):
        return max((k for k, tr in enumerate(self.trips) if t >= tr.t0), default=-1)

    def _offscreen(self):
        bad = []
        for k in range(int(INTRO * FPS) + 1, int(self.end * FPS)):
            t = k / FPS; tr = self.trips[self.index(t)]
            c, w = self.cam(t)
            p, z = project(tr.pos(tr.head(t))[0][None], basis(c), W / w * ER)
            if z[0] < .12 or not (SAFE[0] < p[0, 0] < SAFE[1] and SAFE[2] < p[0, 1] < SAFE[3]):
                bad.append(t)
        return bad

    def _labels(self):
        """Each label appears when the dot first reaches it, on a side clear of other labels and dots."""
        self.labels = []
        font = FONT("lab")
        for k, t in enumerate(self.trips):
            spots = []
            for s in t.info["stops"]:
                if s.get("hide"):
                    continue
                v = vec(s["lat"], s["lon"])
                d = np.arccos(np.clip(t.V @ v, -1, 1)) * ER
                hit = np.nonzero(d < 6)[0]
                at = float(t.D[hit[0] if len(hit) else int(d.argmin())])
                n = next((i for i, x in enumerate(t.parts) if t.D[x[2]] >= at - 1), len(t.parts) - 1)
                if t.parts[n][0] == "leg" and n + 1 < len(t.parts):
                    n += 1  # reached while landing: it belongs with the places around the airport
                spots.append((s, v, at, n))
            for n in {x[3] for x in spots}:
                here = [x for x in spots if x[3] == n]
                part = t.parts[n]
                c, w = self.cam((part[4] + part[5]) / 2)
                B, R = basis(c), W / w * ER
                xy = [project(x[1][None], B, R)[0][0] for x in here]
                boxes = [(x - 12, y - 12, x + 12, y + 12) for x, y in xy]
                if t.home0 and w < 4200:
                    (hx, hy), = project(self.home[None], B, R)[0]
                    hw = font.getlength(self.plan["home"]["label"])
                    boxes.append((hx - hw / 2, hy - 12, hx + hw / 2, hy + 66))
                placed = []
                order = sorted(range(len(here)), key=lambda i: (here[i][0].get("minor", False), here[i][0].get("layover", False)))
                for i in order:
                    s, v, at, _ = here[i]
                    (x, y), tw = xy[i], font.getlength(s["label"])
                    rect = dict(r=(x + 20, y - 22, x + 28 + tw, y + 22), l=(x - 28 - tw, y - 22, x - 20, y + 22),
                                b=(x - tw / 2, y + 20, x + tw / 2, y + 66), t=(x - tw / 2, y - 66, x + tw / 2, y - 20))
                    side = s.get("side")
                    if not side:
                        free = [o for o, q in rect.items() if q[0] >= 30 and q[2] <= 1050 and not any(
                            q[0] < b[2] and b[0] < q[2] and q[1] < b[3] and b[1] < q[3] for j, b in enumerate(boxes) if j != i)]
                        if not free and s.get("minor"):
                            continue  # no room: leave the smaller place out
                        side = free[0] if free else "r" if x < 600 else "l"
                    boxes.append(rect[side])
                    # pulling back squeezes the dots together: find the width where this label meets an earlier one
                    q, limit = rect[side], 1e9
                    for ox, oy, o in placed:
                        for z in np.arange(1.0, 12, .1):
                            dx, dy = (ox - x) * (1 - 1 / z), (oy - y) * (1 - 1 / z)
                            if q[0] < o[2] - dx and o[0] - dx < q[2] and q[1] < o[3] - dy and o[1] - dy < q[3]:
                                limit = min(limit, .92 * w * z)
                                break
                    placed.append((x, y, q))
                    self.labels.append((s["label"], v, k, at, side, bool(s.get("minor")), bool(s.get("layover")), limit))


# ------------------------------------------------------------------ imagery and borders
_F = {}
STYLE = dict(chip=(34, 800), name=(44, 750), big=(156, 850), sub=(40, 600), title=(92, 850), lab=(36, 700), credit=(26, 500))


def FONT(key, size=None):
    k = (key, size)
    if k not in _F:
        f = ImageFont.truetype(str(assets.CACHE / "Archivo.ttf"), size or STYLE[key][0])
        f.set_variation_by_axes([STYLE[key][1], 100])
        _F[k] = f
    return _F[k]


class Ground:
    def __init__(self):
        self.mosaic = {z: np.load(assets.CACHE / f"z{z}.npy", mmap_mode="r") for z in assets.MOSAIC_ZOOMS}
        self.tiles = OrderedDict()
        self.gy, self.gx = np.mgrid[0:H, 0:W].astype(np.float32)

    def tile(self, z, x, y):
        k = (z, x, y)
        if k in self.tiles:
            self.tiles.move_to_end(k)
        else:
            self.tiles[k] = cv2.imread(str(assets.CACHE / "tiles" / str(z) / str(x) / f"{y}.jpeg"))
            if len(self.tiles) > 700:
                self.tiles.popitem(last=False)
        return self.tiles[k]

    def crop(self, z, x0, x1, y0, y1):
        n = 256 * 2 ** z
        if z in self.mosaic:
            m = self.mosaic[z][y0:y1]
            return np.ascontiguousarray(m[:, x0:x1]) if x0 >= 0 and x1 <= n else m[:, np.arange(x0, x1) % n]
        tx0, tx1, ty0, ty1 = x0 // 256, (x1 - 1) // 256, y0 // 256, (y1 - 1) // 256
        big = np.vstack([np.hstack([self.tile(z, x % 2 ** z, y) for x in range(tx0, tx1 + 1)]) for y in range(ty0, ty1 + 1)])
        return np.ascontiguousarray(big[y0 - ty0 * 256:y1 - ty0 * 256, x0 - tx0 * 256:x1 - tx0 * 256])

    def sample(self, z, lat, lon, mask):
        n = 256 * 2 ** z
        px = (lon / (2 * np.pi) + .5) * n - .5
        py = (.5 - np.arcsinh(np.tan(np.clip(lat, -1.4835, 1.4835))) / (2 * np.pi)) * n - .5
        x0, x1 = int(np.floor(px[mask].min())) - 3, int(np.ceil(px[mask].max())) + 4
        y0, y1 = max(0, int(np.floor(py[mask].min())) - 3), min(n, int(np.ceil(py[mask].max())) + 4)
        return cv2.remap(self.crop(z, x0, x1, y0, y1), (px - x0).astype(np.float32), (py - y0).astype(np.float32),
                         cv2.INTER_CUBIC if z == 7 else cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    def draw(self, c, R):
        la, lo = math.asin(max(-1, min(1, c[2]))), math.atan2(c[1], c[0])
        X, Y = (self.gx - CX) / R, (CY - self.gy) / R
        r2 = X * X + Y * Y; mask = r2 < 1; Z = np.sqrt(np.clip(1 - r2, 0, 1))
        sl, cl = math.sin(la), math.cos(la)
        lat = np.arcsin(np.clip(Y * cl + Z * sl, -1, 1)); lon = np.arctan2(X, Z * cl - Y * sl) + lo
        zf = min(max(math.log2(R * 2 * math.pi * max(cl, .35) / 256) + .25, 2), 7)
        z0 = int(zf); f = zf - z0
        im = self.sample(z0, lat, lon, mask)
        if f > .02 and z0 < 7:  # blend two zoom levels so detail never pops in
            im = cv2.addWeighted(im, 1 - f, self.sample(z0 + 1, lat, lon, mask), f, 0)
        im = np.clip(im.astype(np.float32) / 255 * 1.22, 0, 1) ** .88
        g = im.mean(-1, keepdims=True)
        sea = np.clip((im[..., :1] - np.maximum(im[..., 1:2], im[..., 2:3])) * 5, 0, 1)
        im = np.clip(g + (im - g) * (1.06 - .38 * sea), 0, 1) * (1 - .14 * sea)
        if R < 1500:  # edge of the globe, atmosphere, space
            r = np.sqrt(r2) * R; edge = np.clip((R - r) / 1.5 + .5, 0, 1)[..., None]
            limb = (np.clip(1 - Z, 0, 1) ** 2.6 * .55)[..., None]
            im = im * (1 - limb) + np.array([.95, .62, .32], np.float32) * limb * .8
            d = np.clip(r - R, 0, None)
            glow = (np.exp(-d / (R * .045)) * .55 + np.exp(-d / (R * .16)) * .16)[..., None] * np.array([1., .62, .30], np.float32)
            im = im * edge + (np.array([.055, .035, .025], np.float32) + glow) * (1 - edge)
        return im


def borders(name, step=1):
    out = []
    for ft in json.loads((assets.CACHE / name).read_text(encoding="utf-8"))["features"]:
        g = ft["geometry"]
        for L in [] if not g else [g["coordinates"]] if g["type"] == "LineString" else g["coordinates"]:
            a = np.array([p[:2] for p in L])
            a = np.vstack([a[::step], a[-1:]])
            out.append(vec(a[:, 1], a[:, 0]))
    return out


def visible(V, B, R, gap=1.0):
    """Screen polylines for the part of a route on the near side of the globe."""
    P, z = project(V, B, R)
    vis = (z > 0) & (P[:, 0] > -600) & (P[:, 0] < W + 600) & (P[:, 1] > -700) & (P[:, 1] < H + 700)
    out, cur, last = [], [], None
    for p, v in zip(P, vis):
        if v:
            if not cur or abs(p[0] - cur[-1][0]) + abs(p[1] - cur[-1][1]) >= gap:
                cur.append(p)
            last = p
        elif cur:
            out.append(cur); cur = []
    if cur:
        out.append(cur + [last])
    return [np.array(r) for r in out if len(r) > 1]


def stroke(mask, lines, width):
    cv2.polylines(mask, [np.round(s * 16).astype(np.int32) for s in lines], False, 255, width, cv2.LINE_AA, 4)
    return mask


def over(im, mask, col, a):
    m = (mask.astype(np.float32) / 255 * a)[..., None]
    return im * (1 - m) + np.array(col, np.float32) / 255 * m


def rgb(h):
    return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)


def bgr(h):
    return rgb(h)[::-1]


SHADE = (np.clip(1 - np.arange(H) / H / .47, 0, 1) ** .75 * .86).astype(np.float32)[:, None, None]


class Painter:
    def __init__(self, film):
        self.f, self.ground = film, Ground()
        self.nations = borders(assets.BORDERS)
        self.states = [(l, l[0]) for l in borders(assets.STATES, 6)]
        big = f"{film.cum[-1] * film.per_km:,.0f} {film.plan.get('units', 'km')}"
        size = STYLE["big"][0]
        while FONT("big", size).getlength(big) > 940:
            size -= 4
        self.big = size

    def frame(self, t):
        f = self.f
        c, wide = f.cam(t); R = W / wide * ER; B = basis(c)
        im = self.ground.draw(c, R)
        ln = np.zeros((H, W), np.uint8)
        for L in self.nations:
            s = visible(L, B, R, 1.5)
            if s: stroke(ln, s, 2)
        im = over(im, ln, (235, 240, 245), .34)
        a = ease((3800 - wide) / 1500)
        if a > 0:
            ln[:] = 0
            for L, v in self.states:
                if v @ c > .7:
                    s = visible(L, B, R, 1.5)
                    if s: stroke(ln, s, 1)
            im = over(im, ln, (235, 240, 245), .30 * a)
        i, end = f.index(t), f.end
        closing = ease((t - end - .2) / .8)
        done, tip = 0.0, None
        for k in range(i + 1):
            tr = f.trips[k]; col = bgr(tr.info["color"])
            d = tr.head(t) if k == i else tr.D[-1]
            p, n = tr.pos(d)
            if k == i:
                done, tip = d, (p, col)
            s = visible(np.vstack([tr.V[:n], p]), B, R)
            old = ease((t - tr.t1) / .5) if k + 1 < len(f.trips) else 0
            al = 1 - .5 * old * (1 - closing)
            if not s:
                continue
            im = over(im, stroke(np.zeros((H, W), np.uint8), s, 11), (10, 10, 14), .42 * al)
            if k == i or closing > 0:
                h = np.zeros((H // 4, W // 4), np.uint8)
                cv2.polylines(h, [np.round(q * 4).astype(np.int32) for q in s], False, 255, 4, cv2.LINE_AA, 4)
                h = cv2.resize(cv2.GaussianBlur(h, (0, 0), 4), (W, H))
                im = im + (h.astype(np.float32) / 255 * (.55 - .3 * closing) * al)[..., None] * np.array(col, np.float32) / 255
            im = over(im, stroke(np.zeros((H, W), np.uint8), s, 6), col, al)
        home_on = i > 0 or (i == 0 and (f.trips[0].home0 or done >= f.trips[0].D[-1] - 1 and f.trips[0].home1))
        (hx, hy), = project(f.home[None], B, R)[0]
        if home_on and f.home @ c > .05:
            q = (int(hx * 16), int(hy * 16))
            if abs(hx) < 3000 and abs(hy) < 3000:
                cv2.circle(im, q, 9 * 16, (1, 1, 1), -1, cv2.LINE_AA, 4); cv2.circle(im, q, 5 * 16, (.12, .1, .1), -1, cv2.LINE_AA, 4)
        if tip and t < end + .3 and tip[0] @ c > 0:
            (x, y), = project(tip[0][None], B, R)[0]
            r2 = (self.ground.gx - x) ** 2 + (self.ground.gy - y) ** 2
            g = np.exp(-r2 / (2 * (19 * (1 + .12 * math.sin(t * 9))) ** 2)) * .6 + np.exp(-r2 / (2 * 58 ** 2)) * .25
            im = np.minimum(im + g[..., None] * np.array(tip[1], np.float32) / 255, 1)
            cv2.circle(im, (int(x * 16), int(y * 16)), 12 * 16, (1, 1, 1), -1, cv2.LINE_AA, 4)
        im = im * (1 - SHADE) + np.array([.05, .045, .03], np.float32) * SHADE
        base = Image.fromarray((np.clip(im, 0, 1) * 255 + .5).astype(np.uint8)[..., ::-1]).convert("RGBA")
        top = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        self.text(ImageDraw.Draw(top), t, i, done, B, R, wide, home_on)
        return np.asarray(Image.alpha_composite(base, top).convert("RGB"))

    def text(self, d, t, i, done, B, R, wide, home_on):
        f, plan = self.f, self.f.plan
        ink = lambda a, c="#FFFFFF": (*rgb(c), int(255 * max(0, min(1, a))))

        def label(txt, v, a, side, dot=True):
            if a <= 0 or v @ B[0] < .1:
                return
            (x, y), = project(v[None], B, R)[0]
            if not (-20 < x < W + 20 and 610 < y < 1800):
                return
            font = FONT("lab"); w = font.getlength(txt)
            room = 1070 - (x + w + 24) if side == "r" else x - w - 24 - 10 if side == "l" else 40
            a *= ease(room / 40)  # fade at the frame edge; switching sides could cover a neighbour
            if a <= 0:
                return
            px, py = dict(r=(x + 24, y - 22), l=(x - 24 - w, y - 22), b=(x - w / 2, y + 22), t=(x - w / 2, y - 64))[side]
            if dot:
                d.ellipse([x - 7, y - 7, x + 7, y + 7], fill=ink(a), outline=(20, 20, 25, int(200 * a)), width=2)
            d.text((min(max(px, 30), 1050 - w), py), txt, font=font, fill=ink(a), stroke_width=4, stroke_fill=(12, 12, 16, int(190 * a)))
        if i >= 0 and t < f.end + .4:
            tr = f.trips[i]
            for txt, v, k, at, side, minor, layover, limit in f.labels:
                if k != i or done < at - 1e-6:
                    continue
                q = t  # how long the dot has been past this place
                while q > tr.t0 and t - q < .25 and tr.head(q) >= at:
                    q -= 1 / 60
                a = ease((t - q) / .22) if tr.head(tr.t0) < at else 1
                a *= 1 - (ease((t - tr.t1 + .12) / .12) if i + 1 < len(f.trips) else ease((t - f.end) / .35))
                a *= ease((2400 - wide) / 900) if minor else 1 if layover else ease((6500 - wide) / 2500)
                a *= ease((limit - wide) / (.12 * limit))
                label(txt, v, a, side)
            if home_on and t < f.end:
                label(plan["home"]["label"], f.home, ease((4200 - wide) / 1500), "b", False)
        x0 = 70
        if t < INTRO + .25:
            a = 1 - ease((t - INTRO + .15) / .3)
            for n, line in enumerate(plan["title"]):
                x = x0
                size = STYLE["title"][0]
                while FONT("title", size).getlength(re.sub(r"[{}]", "", line)) > 940: size -= 4
                for part in re.split(r"(\{.*?\})", line):  # {braces} mark the coloured words
                    txt = part.strip("{}") if part.startswith("{") else part
                    d.text((x, 300 + 100 * n), txt, font=FONT("title", size), fill=ink(a, f.trips[0].info["color"] if part.startswith("{") else "#FFFFFF"))
                    x += FONT("title", size).getlength(txt)
        if i < 0 or t < INTRO + .1:
            return
        a = ease((t - INTRO - .1) / .3)
        if t < f.end:
            tr = f.trips[i]; col = tr.info["color"]
            b = a * (ease((t - tr.t0) / .18) if i else 1)
            dark = (20, 20, 24, int(255 * b))
            d.ellipse([x0, 272, x0 + 60, 332], fill=ink(b, col)); d.text((x0 + 30, 303), str(i + 1), font=FONT("chip"), fill=dark, anchor="mm")
            size = STYLE["name"][0]
            while FONT("name", size).getlength(tr.info["name"]) > 860: size -= 2
            d.text((x0 + 78, 303), tr.info["name"], font=FONT("name", size), fill=ink(b), anchor="lm")
            d.text((x0, 540), tr.info["dates"], font=FONT("sub"), fill=ink(b, col))
        else:
            b = ease((t - f.end - .15) / .4)
            d.text((x0, 303), plan.get("end_title", "My year"), font=FONT("name"), fill=ink(b), anchor="lm")
            for n, line in enumerate(plan.get("summary", [])[:2]):
                late = ease((t - f.end - .15 - .85 * n) / .4)
                d.text((x0, 540 + 54 * n), line, font=FONT("sub"), fill=ink(late, "#FFFFFF" if n else f.trips[0].info["color"]))
            d.text((540, 1770), "Imagery: NASA Blue Marble  ·  Borders: Natural Earth", font=FONT("credit"), fill=ink(.7 * ease((t - f.end - 1) / .4)), anchor="mm")
        v = (f.cum[i] + done) * f.per_km
        d.text((x0 - 6, 510), f"{v:,.0f} {plan.get('units', 'km')}", font=FONT("big", self.big), fill=ink(a), anchor="ls",
               features=["tnum"] if features.check("raqm") else None)


# ------------------------------------------------------------------ output
def ffmpeg():
    exe = shutil.which("ffmpeg")
    if not exe:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
    return exe


def encode(painter, a, b, out):
    p = subprocess.Popen([ffmpeg(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
                          "-c:v", "libx264", "-preset", "fast", "-b:v", "14M", "-maxrate", "20M", "-bufsize", "28M", "-g", "30", "-pix_fmt", "yuv420p", out],
                         stdin=subprocess.PIPE)
    for k in range(a, b):
        p.stdin.write(painter.frame(k / FPS).tobytes())
        print(".", end="", flush=True)
    p.stdin.close()
    if p.wait():
        sys.exit("ffmpeg failed")


def spawn(args, n):
    me = [sys.executable, str(Path(__file__).resolve())]
    ps = [subprocess.Popen(me + args(k), stdout=subprocess.PIPE if k < n - 1 else None) for k in range(n)]
    if any([p.wait() for p in ps]) :
        sys.exit("A render worker failed")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", default="work")
    ap.add_argument("--out", default="output/travel-map.mp4")
    ap.add_argument("--seconds", type=float, help="video length (default: the plan's, 28)")
    ap.add_argument("--preview", nargs="?", const="", metavar="JPG", help="draw a contact sheet instead of the video")
    ap.add_argument("--frames", type=int, default=24, help="frames on the contact sheet")
    ap.add_argument("--at", type=float, nargs="+", help="save single full-size frames at these seconds")
    ap.add_argument("--jobs", type=int, default=max(1, min(8, (os.cpu_count() or 2) - 1 or 1)))
    ap.add_argument("--part", nargs=3, help=argparse.SUPPRESS)
    a = ap.parse_args()
    if not assets.ready():
        assets.main()
    film = Film(a.work, a.seconds)
    if a.part:
        return encode(Painter(film), int(a.part[0]), int(a.part[1]), a.part[2])
    for n, t in enumerate(film.trips, 1):
        print(f"{t.t0:5.1f}s  {n:>2}. {t.info['name']} ({t.len:.1f}s)")
    print(f"{film.end:5.1f}s  closing view, {film.cum[-1] * film.per_km:,.0f} {film.plan.get('units', 'km')} in total")
    if film.scale < .72:
        print(f"WARNING: trips run at {film.scale:.0%} of a comfortable pace. Use more --seconds, a larger --min-km, or drop trips.")
    if film.lost:
        print(f"WARNING: the dot is outside the open part of the frame in {film.lost} frames.")
    work = Path(a.work)
    if a.at:
        p = Painter(film)
        for t in a.at:
            Image.fromarray(p.frame(t)).save(work / f"frame-{t:05.2f}.png"); print(work / f"frame-{t:05.2f}.png")
        return
    if a.preview is not None:
        p, n = Painter(film), a.frames
        cols = 8 if n > 12 else max(1, min(n, 6)); rows = -(-n // cols)
        sheet = Image.new("RGB", (cols * 270, rows * 480))
        for k in range(n):
            sheet.paste(Image.fromarray(p.frame((k + .5) * film.dur / n)).resize((268, 476), Image.LANCZOS), (k % cols * 270, k // cols * 480))
        out = Path(a.preview or work / "preview.jpg"); sheet.save(out, quality=88); print("Contact sheet:", out)
        return
    total = round(film.dur * FPS)
    jobs = max(1, min(a.jobs, total // 30 or 1))
    cuts = [round(total * k / jobs) for k in range(jobs + 1)]
    out = Path(a.out); out.parent.mkdir(parents=True, exist_ok=True)
    parts = [work / f"part{k}.mp4" for k in range(jobs)]
    spawn(lambda k: ["--work", a.work, "--part", str(cuts[k]), str(cuts[k + 1]), str(parts[k])] + (["--seconds", str(a.seconds)] if a.seconds else []), jobs)
    lst = work / "parts.txt"; lst.write_text("".join(f"file '{p.name}'\n" for p in parts))
    tmp = out.with_name(out.stem + ".part.mp4")
    subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-f", "concat", "-i", str(lst), "-c", "copy", "-movflags", "+faststart", str(tmp)], check=True)
    tmp.replace(out)
    for p in parts + [lst]:
        p.unlink()
    print(f"\nDone: {out} ({film.dur:g} s, {W}x{H}, {out.stat().st_size / 1e6:.0f} MB, no sound)")


if __name__ == "__main__":
    main()
