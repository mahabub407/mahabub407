#!/usr/bin/env python3
"""Draw assets/globe.svg: a turning globe with one point of light for each pull request
merged into someone else's repository, and my own public projects as the gold points.

Run by .github/workflows/globe.yml. Uses only the Python standard library.
The picture is only redrawn when the merged count goes up or my list of projects
changes. If GitHub fails, gives an incomplete answer or a lower count, the last
picture is kept. Each point keeps its place on the globe when new ones are added,
and new merges and new projects flare up once when the page is opened.
"""
import argparse, json, math, os, random, sys, urllib.parse, urllib.request
from datetime import datetime, timezone

USER = "mahabub407"
SANS = "-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif"
MAX_NEW_HIGHLIGHTS = 30
N_SAMPLES = 48

# ---------------------------------------------------------------- GitHub search
def fetch_merged(token):
    """Return (count, repos) or raise. Counts PRs by USER merged into repos USER doesn't own."""
    q = f"author:{USER} type:pr is:merged -user:{USER}"
    repos, total, page = set(), None, 1
    while True:
        url = "https://api.github.com/search/issues?" + urllib.parse.urlencode({"q": q, "per_page": 100, "page": page})
        req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                   "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "profile-globe"})
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.load(r)
        if data.get("incomplete_results"):
            raise RuntimeError("GitHub search returned incomplete results")
        total = data["total_count"]
        items = data.get("items", [])
        repos.update(i["repository_url"] for i in items)
        if not items or page * 100 >= min(total, 1000):
            break
        page += 1
    return total, len(repos)

def _get(url, token):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "profile-globe"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

def fetch_projects(token):
    """My own public repos, oldest first, leaving out forks, archived repos and this profile repo.
    Uses the public list of my repos, so private repos are never read."""
    names, page = [], 1
    while True:
        data = _get(f"https://api.github.com/users/{USER}/repos?" + urllib.parse.urlencode(
            {"type": "owner", "sort": "created", "direction": "asc", "per_page": 100, "page": page}), token)
        if not isinstance(data, list):
            raise RuntimeError("GitHub gave an unexpected answer for the list of repositories")
        for r in data:
            if (r.get("private") or r.get("fork") or r.get("archived") or r.get("visibility", "public") != "public"
                    or r["owner"]["login"].lower() != USER or r["name"].lower() == USER):
                continue
            names.append(r["name"])
        if len(data) < 100:
            return names
        page += 1


# ---------------------------------------------------------------- animation model
TKEYS = ("tx", "ty", "sx", "sy", "ky", "rot")
DEF = {"o": 1.0, "sx": 1.0, "sy": 1.0}

class Anim:
    def __init__(self, kf, dur, delay=0.0, loop=True, rest=None):
        keys, full, prev = set(), [], {}
        for _, p in kf: keys |= set(p)
        for pct, p in kf:
            cur = {**prev, **p}
            for k in keys: cur.setdefault(k, DEF.get(k, 0.0))
            full.append((pct, cur)); prev = cur
        self.kf, self.dur, self.delay, self.loop = full, dur, delay, loop
        self.rest_t = rest  # time whose state is shown when motion is off

    def at(self, t):
        local = t - self.delay
        if local <= 0 and not self.loop: return self.kf[0][1]
        x = (local % self.dur) / self.dur if self.loop else min(1, local / self.dur)
        for (p0, a), (p1, b) in zip(self.kf, self.kf[1:]):
            if p0 <= x <= p1:
                f = 0 if p1 == p0 else (x - p0) / (p1 - p0)
                return {k: a[k] + (b[k] - a[k]) * f for k in a}
        return self.kf[-1][1]

def _tf(p, css):
    if not any(k in p for k in TKEYS): return None
    u = "px" if css else ""
    sep = "," if css else " "
    parts = [f'translate({p.get("tx",0):.2f}{u}{sep}{p.get("ty",0):.2f}{u})']
    if "sx" in p or "sy" in p:
        parts.append(f'scale({p.get("sx",1):.4f}{sep}{p.get("sy",1):.4f})')
    if "ky" in p: parts.append(f'skewY({p["ky"]:.3f}{"deg" if css else ""})')
    if "rot" in p: parts.append(f'rotate({p["rot"]:.3f}{"deg" if css else ""})')
    return " ".join(parts)

def attrs(p):
    out, t = [], _tf(p, False)
    if t: out.append(f'transform="{t}"')
    if "o" in p: out.append(f'opacity="{max(0, min(1, p["o"])):.3f}"')
    return " ".join(out)

def css(p):
    out, t = [], _tf(p, True)
    if t: out.append(f"transform:{t}")
    if "o" in p: out.append(f'opacity:{max(0, min(1, p["o"])):.3f}')
    return ";".join(out)

class Scene:
    def __init__(self, w, h, label):
        self.w, self.h, self.label, self.items = w, h, label, []
    def add(self, markup, anim=None, flare=None):
        self.items.append((markup, anim, flare))
    def _svg(self, body, style=""):
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" '
                f'viewBox="0 0 {self.w} {self.h}" role="img" aria-label="{self.label}">{style}{"".join(body)}</svg>\n')
    @staticmethod
    def _rest(an):
        return an.at(an.rest_t if an.rest_t is not None else 0)
    def animated(self):
        kfs, cls, rules, body = {}, {}, [], []
        def klass(an):
            text = "".join(f"{pct*100:.3g}%{{{css(p)}}}" for pct, p in an.kf)
            if text not in kfs:
                kfs[text] = f"k{len(kfs)+1}"; rules.append(f"@keyframes {kfs[text]}{{{text}}}")
            key = (kfs[text], an.dur, round(an.delay, 3), an.loop)
            if key not in cls:
                cls[key] = f"a{len(cls)+1}"
                rules.append(f".{cls[key]}{{animation:{key[0]} {an.dur}s linear {key[2]}s "
                             f"{'infinite' if an.loop else 1} both}}")
            return f'class="an {cls[key]}" ' + attrs(self._rest(an))
        for markup, an, fl in self.items:
            m = markup.replace("{A}", klass(an) if an else "")
            body.append(m.replace("{B}", klass(fl) if fl else ""))
        style = ("<style>.an{transform-box:view-box;transform-origin:0 0}" + "".join(rules) +
                 "@media (prefers-reduced-motion:reduce){.an{animation:none!important}}</style>")
        return self._svg(body, style)
    def frame(self, t):
        return self._svg([m.replace("{A}", attrs(a.at(t)) if a else "").replace("{B}", attrs(f.at(t)) if f else "")
                          for m, a, f in self.items])
    def still(self):
        return self._svg([m.replace("{A}", attrs(self._rest(a)) if a else "").replace("{B}", attrs(self._rest(f)) if f else "")
                          for m, a, f in self.items])

# ---------------------------------------------------------------- the globe
def line(x, y, s, size=15, fill="#aab5d3", w=400):
    return (f'<text x="{x}" y="{y}" font-family="{SANS}" font-size="{size}" font-weight="{w}" fill="{fill}" '
            f'text-anchor="middle">{s}</text>')

def panel(W, H):
    return (f'<rect x="0.5" y="0.5" width="{W-1}" height="{H-1}" rx="18" fill="#070b18" stroke="#1b2442"/>')

# ------------------------------------------------------------------ 1. globe of merged pull requests
def globe(count, repos, projects, new_from=None, new_projects=(), period=16.0):
    W, H = 900, 520
    cx, cy, R, tau = 450, 236, 170, math.radians(22)
    s = Scene(W, H, f"Mahabub Hossain. A turning globe made of {count} points of light, one for each pull request "
                    f"merged into {repos} other projects. The {len(projects)} brighter gold points are my own projects: "
                    + ", ".join(projects) + ".")
    s.add(panel(W, H))
    s.add(f'<circle cx="{cx}" cy="{cy}" r="{R+60}" fill="#0d1733" opacity="0.35"/>')
    s.add(f'<circle cx="{cx}" cy="{cy}" r="{R+28}" fill="#0f1c3d" opacity="0.35"/>')
    bands = [math.radians(d) for d in range(-72, 73, 12)]
    weights = [math.cos(b) for b in bands]
    def ring(lat, front):
        """The part of a latitude line that faces the viewer (front) or is hidden (back)."""
        segs, cur = [], []
        for k in range(121):
            th = 2*math.pi*k/120
            X, Y, Z = R*math.cos(lat)*math.cos(th), R*math.sin(lat), R*math.cos(lat)*math.sin(th)
            vis = (Z*math.cos(tau) + Y*math.sin(tau)) > 0
            if vis == front:
                cur.append((cx + X, cy - Y*math.cos(tau) + Z*math.sin(tau)))
            elif cur:
                segs.append(cur); cur = []
        if cur: segs.append(cur)
        d = " ".join("M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in seg) for seg in segs if len(seg) > 1)
        if not d: return ""
        return (f'<path d="{d}" fill="none" stroke="{"#3a5aa8" if front else "#26386b"}" '
                f'stroke-width="{1.1 if front else 0.8}" opacity="{0.55 if front else 0.4}"/>')
    def track(lat, big):
        """Keyframes for a point at longitude 0 on latitude lat; returns (front kf, back kf)."""
        fk, bk = [], []
        for k in range(N_SAMPLES + 1):
            th = 2 * math.pi * k / N_SAMPLES
            X, Y, Z = R*math.cos(lat)*math.cos(th), R*math.sin(lat), R*math.cos(lat)*math.sin(th)
            x, y = cx + X, cy - Y*math.cos(tau) + Z*math.sin(tau)
            d = (Z*math.cos(tau) + Y*math.sin(tau)) / R  # toward the viewer, -1..1
            sc = (0.6 + 0.7*(d + 1)/2) * (1.6 if big else 1)
            fo = 0.3 + 0.7*d if d > 0 else 0.0
            bo = 0.3 + 0.2*d if d <= 0 else 0.0
            pct = k / N_SAMPLES
            fk.append((pct, {"tx": x, "ty": y, "sx": sc, "sy": sc, "o": fo}))
            bk.append((pct, {"tx": x, "ty": y, "sx": sc, "sy": sc, "o": bo}))
        return fk, bk
    cache = {}
    def kf(lat, big):
        if (lat, big) not in cache: cache[(lat, big)] = track(lat, big)
        return cache[(lat, big)]
    pts = []
    first_new = count if new_from is None else max(new_from, count - MAX_NEW_HIGHLIGHTS)
    for i in range(count):  # each point's place depends only on its own number, so old points never move
        rnd = random.Random(f"{USER}-pr-{i}")
        lat = rnd.choices(bands, weights)[0]
        pts.append((lat, rnd.uniform(0, 1), False, i >= first_new))
    for name in projects:  # each project's place depends only on its name
        rnd = random.Random(f"{USER}-project-{name}")
        pts.append((rnd.choice(bands[2:-2]), rnd.uniform(0, 1), True, name in new_projects))
    back, front, k = [], [], 0
    for lat, phase, big, new in pts:
        fk, bk = kf(lat, big)
        delay = -phase * period
        col = "#ffcf6e" if big else "#b9ccff"
        glow = '<circle r="6" fill="#ffcf6e" opacity="0.35"/>' if big else ""
        flare = None
        if new:  # a ring that grows and fades once, a short while after the page opens
            flare = Anim([(0, {"o": 0, "sx": 0.3, "sy": 0.3}), (0.3, {"o": 1, "sx": 1.2, "sy": 1.2}),
                          (1, {"o": 0, "sx": 2.6, "sy": 2.6})], 2.2, 1.5 + 0.35 * k, loop=False)
            k += 1
            ring_el = '<circle {B} r="10" fill="none" stroke="#ffcf6e" stroke-width="2"/>'
        else:
            ring_el = ""
        dot = f'<g {{A}}>{glow}<circle r="2.6" fill="{col}"/>{ring_el}</g>'
        back.append((dot, Anim(bk, period, delay), flare))
        front.append((dot, Anim(fk, period, delay), flare))
    for lat in bands[::2]: s.add(ring(lat, False))
    for m, a, f in back: s.add(m, a, f)
    s.add(f'<circle cx="{cx}" cy="{cy}" r="{R}" fill="#0a1430" opacity="0.72"/>')
    s.add(f'<circle cx="{cx}" cy="{cy}" r="{R}" fill="none" stroke="#3a5aa8" stroke-width="1.2" opacity="0.6"/>')
    for lat in bands[::2]: s.add(ring(lat, True))
    for m, a, f in front: s.add(m, a, f)
    s.add(line(cx, 468, "Mahabub Hossain", 24, "#eef2ff", 700))
    s.add(line(cx, 496, f"{count} pull requests merged into {repos} projects · my own {len(projects)} in gold", 14))
    return s


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="assets/globe.svg")
    ap.add_argument("--state", default="assets/globe-state.json")
    ap.add_argument("--count", type=int, help="testing: use this merged count instead of asking GitHub")
    ap.add_argument("--repos", type=int, help="testing: with --count, the number of projects merged into")
    ap.add_argument("--projects", help="testing: comma-separated project names instead of asking GitHub")
    a = ap.parse_args()

    state = {}
    if os.path.exists(a.state):
        with open(a.state) as f:
            state = json.load(f)
    token = os.environ.get("GITHUB_TOKEN")
    try:
        if a.count is not None:
            count, repos = a.count, a.repos or state.get("repos", 0)
        else:
            count, repos = fetch_merged(token)
        projects = a.projects.split(",") if a.projects is not None else fetch_projects(token)
    except Exception as e:  # network error, rate limit, incomplete answer: keep the last picture
        print(f"Kept the last picture: GitHub didn't answer in full ({e})")
        return 0
    projects = [p for p in projects if p]
    last, last_projects = state.get("count"), state.get("projects")
    if not projects and last_projects:
        print("Kept the last picture: GitHub listed none of my projects, which looks like a bad answer")
        return 0
    if last is not None and count < last:
        print(f"Kept the last picture: search gave {count}, lower than the last good count {last}")
        return 0
    if count == last and projects == last_projects and os.path.exists(a.out):
        print(f"No change: still {count} merged pull requests and {len(projects)} projects")
        return 0
    if last is not None:
        repos = max(repos, state.get("repos", 0))
    new_from = last if last is not None and count > last else None
    new_projects = [p for p in projects if p not in last_projects] if last_projects is not None else []
    svg = globe(count, repos, projects, new_from, new_projects).animated()
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w") as f:
        f.write(svg)
    with open(a.state, "w") as f:
        json.dump({"count": count, "repos": repos, "projects": projects, "previous": last,
                   "new_projects": new_projects,
                   "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}, f, indent=2)
        f.write("\n")
    gone = [p for p in (last_projects or []) if p not in projects]
    print(f"Drew {count} points ({repos} projects merged into) and {len(projects)} projects of my own; "
          f"last count was {last}; new projects: {new_projects or 'none'}; removed: {gone or 'none'}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
