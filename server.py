#!/usr/bin/env python3
"""On Air door sign server: serves the pages, holds the manual status override,
and stores the streamer/settings config. Runs on the netbook.
Phone hits http://doorsign.local (or the netbook IP) on the home network."""
import copy
import json
import os
import re
import subprocess
import time
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import nightshift
import tiktok
import weather

PORT = int(os.environ.get("PORT", "80"))
ROOT = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(ROOT, "state.json")
CONFIG_FILE = os.path.join(ROOT, "config.json")
AUTO = {"mode": "auto"}
DEFAULT_CONFIG = {"maxHeight": 360, "muted": True, "sleepIdle": True, "streamers": [], "rev": 0,
                  "weather": weather.default_weather(), "nightshift": nightshift.default_night()}
PREVIEW = {"k": nightshift.NORMAL_K, "until": 0.0}   # strength slider on the config page
AWAKE = {"awake": True, "t": 0.0}   # last report from the sign page (in memory only)
ALLOWED_HEIGHTS = (0, 160, 360, 480, 720)   # 0 = no video
NET_HELPER = "/usr/local/sbin/doorsign-net"   # root helper, called through sudo


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


# ---------- network page helper ----------
def net_helper(cmd, payload=None, timeout=40):
    try:
        r = subprocess.run(["sudo", "-n", NET_HELPER, cmd],
                           input=json.dumps(payload or {}), capture_output=True,
                           text=True, timeout=timeout)
        out = json.loads(r.stdout) if r.stdout.strip() else {}
        if r.returncode != 0 and "error" not in out:
            out["error"] = (r.stderr.strip()[-200:] or "helper failed")
        return out
    except subprocess.TimeoutExpired:
        return {"error": "timed out"}
    except Exception as e:
        return {"error": str(e)}


# ---------- weather ----------
TT = tiktok.Poller(lambda: [x["tiktok"] for x in load_config().get("streamers", []) if x.get("tiktok")])
WX = weather.Fetcher(lambda: load_config(), os.path.join(ROOT, "weather-cache.json"))


def weather_now(cfg):
    """Should the sign show the weather right now? (enabled, ZIP set, data fresh, inside a time window)"""
    w = cfg["weather"]
    return bool(w["enabled"] and w["zip"] and WX.zip == w["zip"] and WX.active_now(w["windows"]))


# ---------- night shift ----------
def night_info(cfg, now=None):
    """Target white point right now. Uses the weather ZIP's location; 6500K = normal colours."""
    n = cfg["nightshift"]
    out = {"enabled": n["enabled"], "nightKelvin": n["kelvin"], "kelvin": nightshift.NORMAL_K,
           "factor": 0.0, "zip": cfg["weather"]["zip"], "needZip": False, "place": ""}
    if not n["enabled"]:
        return out
    geo = WX.geo.get(out["zip"]) if out["zip"] else None
    if not geo:
        out["needZip"] = not out["zip"]
        return out
    out["kelvin"], out["factor"] = nightshift.kelvin_now(now or time.time(), geo[0], geo[1], n["kelvin"])
    out["place"] = geo[2]
    return out


# ---------- manual status ----------
def load_state():
    try:
        with open(STATE_FILE) as f:
            s = json.load(f)
    except Exception:
        return dict(AUTO)
    if s.get("mode") == "manual" and s.get("until") and time.time() > s["until"]:
        return dict(AUTO)          # timer ran out, back to automatic
    return s


# ---------- config ----------
def load_config():
    try:
        with open(CONFIG_FILE) as f:
            c = json.load(f)
    except Exception:
        return copy.deepcopy(DEFAULT_CONFIG)
    out = copy.deepcopy(DEFAULT_CONFIG)
    for k in DEFAULT_CONFIG:
        if k in c:
            out[k] = c[k]
    out["weather"] = weather.clean_config(out["weather"]) if "weather" in c else weather.default_weather()
    out["nightshift"] = nightshift.clean_config(c.get("nightshift"))
    return out


def clean_streamer(s):
    name = str(s.get("name", "")).strip()[:40]
    obs = str(s.get("obs", "")).strip().replace("ws://", "").rstrip("/")
    if obs and ":" not in obs:
        obs += ":4455"
    twitch = str(s.get("twitch", "")).strip().lower().rstrip("/").split("/")[-1]
    tt = tiktok.clean_user(s.get("tiktok", ""))
    has_obs = bool(obs and twitch)       # OBS detection needs the address; Twitch gives the video
    if not has_obs and not tt:
        return None
    return {
        "name": name or twitch or tt,
        "obs": obs[:80] if has_obs else "",
        "password": str(s.get("password", ""))[:128] if has_obs else "",
        "twitch": twitch[:40] if has_obs else "",
        "tiktok": tt,
    }


def build_config(body):
    streamers = []
    for s in (body.get("streamers") or [])[:8]:
        if isinstance(s, dict):
            c = clean_streamer(s)
            if c:
                streamers.append(c)
    try:
        height = int(body.get("maxHeight", 360))
    except Exception:
        height = 360
    if height not in ALLOWED_HEIGHTS:
        height = 360
    return {
        "maxHeight": height,
        "muted": bool(body.get("muted", True)),
        "sleepIdle": bool(body.get("sleepIdle", True)),
        "weather": weather.clean_config(body.get("weather")),
        "nightshift": nightshift.clean_config(body.get("nightshift")),
        "streamers": streamers,
        "rev": int(time.time() * 1000),   # sign reloads itself when this changes
    }


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=ROOT, **k)

    def _json(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n) or b"{}")

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/state":
            s = load_state()
            cfg = load_config()
            s["cfgRev"] = cfg["rev"]
            s["weatherNow"] = weather_now(cfg)
            s["tiktok"] = TT.live_map()
            try: s["uiRev"] = int(os.path.getmtime(os.path.join(ROOT, "onair.html")))
            except OSError: s["uiRev"] = 0
            return self._json(s)
        if path in ("/api/config",):
            return self._json(load_config())
        if path == "/api/tiktok":
            return self._json(TT.status())
        if path == "/weather":
            v = WX.view()
            return self._json({"ok": True, **v} if v else {"ok": False, "error": WX.error or "no data yet"})
        if path == "/api/zip":
            z = urllib.parse.parse_qs(self.path.partition("?")[2]).get("zip", [""])[0]
            try:
                return self._json({"ok": True, "place": weather.lookup_zip(z.strip())[2]})
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)})
            except Exception:
                return self._json({"ok": False, "error": "Can't reach the ZIP lookup service"})
        if path == "/awake":
            return self._json({"awake": AWAKE["awake"], "age": time.time() - AWAKE["t"],
                               "sleepIdle": load_config()["sleepIdle"],
                               "kelvin": (PREVIEW["k"] if time.time() < PREVIEW["until"]
                                          else night_info(load_config())["kelvin"])})
        if path == "/api/night":
            return self._json(night_info(load_config()))
        if path in ("/config", "/config/", "/network", "/network/"):
            self.path = "/config.html"      # /network is the old address
            return super().do_GET()
        if path == "/net/status":
            return self._json(net_helper("status"))
        if path == "/net/scan":
            return self._json(net_helper("scan", timeout=60))
        if path == "/":
            self.path = "/control.html"   # bare address = phone control page; the sign itself uses /onair.html
        return super().do_GET()

    def do_POST(self):
        path = self.path.split("?")[0]
        try:
            body = self._body()
        except Exception:
            return self._json({"error": "bad request"}, 400)

        if path == "/api/night/preview":     # show the warm colors for 10 s, then back to the real schedule
            try:
                k = max(nightshift.MIN_K, min(nightshift.NORMAL_K, int(body.get("kelvin", 3500))))
            except Exception:
                k = 3500
            PREVIEW["k"], PREVIEW["until"] = k, time.time() + 10
            return self._json({"ok": True, "kelvin": k, "seconds": 10})

        if path == "/set":
            if body.get("mode") == "manual":
                try:
                    minutes = max(0, int(body.get("minutes") or 0))
                except Exception:
                    minutes = 0
                until = (time.time() + minutes * 60) if minutes else None
                try:                                   # "until 6 PM": the phone sends the exact moment
                    ts = float(body.get("untilTs") or 0)
                    if time.time() < ts <= time.time() + 7 * 86400:
                        until = ts
                except Exception:
                    pass
                s = {
                    "mode": "manual",
                    "title": (str(body.get("title") or "").strip()[:60]) or "Unavailable",
                    "footer": (str(body.get("footer") or "").strip()[:80]) or "Do Not Disturb",
                    "until": until,
                }
            else:
                s = dict(AUTO)
            write_json(STATE_FILE, s)
            return self._json(s)

        if path == "/awake":
            AWAKE["awake"] = bool(body.get("awake", True))
            AWAKE["t"] = time.time()
            return self._json({"ok": True})

        if path in ("/config", "/api/config"):
            c = build_config(body)
            write_json(CONFIG_FILE, c)
            return self._json(c)

        if path == "/net/connect":
            return self._json(net_helper("connect", body, timeout=30))
        if path == "/net/forget":
            return self._json(net_helper("forget", timeout=30))
        if path == "/net/eth":
            return self._json(net_helper("eth_apply", body, timeout=30))
        if path == "/net/eth/confirm":
            return self._json(net_helper("eth_confirm", timeout=20))
        if path == "/net/eth/revert":
            return self._json(net_helper("eth_revert", timeout=20))

        self.send_error(404)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    WX.start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
