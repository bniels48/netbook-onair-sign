#!/usr/bin/env python3
"""On Air door sign server: serves the pages, holds the manual status override,
and stores the streamer/settings config. Runs on the netbook.
Phone hits http://doorsign.local (or the netbook IP) on the home network."""
import copy
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import brightness
import nightshift
import themes
import tiktok
import weather

PORT = int(os.environ.get("PORT", "80"))
ROOT = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(ROOT, "state.json")
CONFIG_FILE = os.path.join(ROOT, "config.json")
AUTO = {"mode": "auto"}
DEFAULT_CONFIG = {"sleepIdle": True, "streamers": [], "rev": 0,
                  "weather": weather.default_weather(), "nightshift": nightshift.default_night()}
PREVIEW = {"k": nightshift.NORMAL_K, "until": 0.0}   # strength slider on the config page
AWAKE = {"awake": True, "live": False, "t": 0.0}   # last report from the sign page (in memory only)
NET_HELPER = "/usr/local/sbin/doorsign-net"   # root helper, called through sudo
MAX_BODY = 256 * 1024
# the only files this server hands out; config.json and friends hold passwords and stay private
PAGES = {"/": "control.html", "/control.html": "control.html", "/onair.html": "onair.html",
         "/config": "config.html", "/config.html": "config.html", "/network": "config.html",   # /network is the old address
         "/themes": "themes.html", "/themes.html": "themes.html", "/view": "view.html", "/view.html": "view.html"}
# what the sign page may load: itself, and OBS over ws://
SIGN_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; font-src 'self' data:; connect-src 'self' ws: wss:; object-src 'none'; frame-ancestors 'self'")


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f)
        f.flush()
        os.fsync(f.fileno())       # this machine loses power without warning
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
TH = themes.Store(ROOT)
BL = brightness.Backlight(ROOT)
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
_cfg_lock = threading.Lock()
_cfg = {"stamp": None, "cfg": None}


def _read_config():
    for path in (CONFIG_FILE, CONFIG_FILE + ".bak"):     # the last good copy, if a crash ate the real one
        try:
            with open(path) as f:
                c = json.load(f)
        except Exception:
            continue
        out = copy.deepcopy(DEFAULT_CONFIG)
        for k in DEFAULT_CONFIG:
            if k in c:
                out[k] = c[k]
        out["weather"] = weather.clean_config(out["weather"]) if "weather" in c else weather.default_weather()
        out["nightshift"] = nightshift.clean_config(c.get("nightshift"))
        return out
    return copy.deepcopy(DEFAULT_CONFIG)


def load_config():
    """The settings. Asked for several times a second, so the file is only parsed again when it changes.
    Callers must not modify the result."""
    try:
        st = os.stat(CONFIG_FILE)
        stamp = (st.st_mtime_ns, st.st_size)
    except OSError:
        stamp = "none"
    with _cfg_lock:
        if _cfg["stamp"] != stamp:
            _cfg["cfg"], _cfg["stamp"] = _read_config(), stamp
        return _cfg["cfg"]


def save_config(c):
    try:
        with open(CONFIG_FILE) as f:
            json.load(f)
        shutil.copy2(CONFIG_FILE, CONFIG_FILE + ".bak")
    except Exception:
        pass
    write_json(CONFIG_FILE, c)


def public_config(cfg):
    """The settings without the OBS passwords, for every browser that isn't the sign itself."""
    c = copy.deepcopy(cfg)
    for x in c["streamers"]:
        x["hasPassword"] = bool(x.get("password"))
        x["password"] = ""
    return c


def keep_passwords(body, old):
    """A blank password with hasPassword set means "unchanged", but only for the same OBS address."""
    saved = {x.get("obs"): x.get("password", "") for x in old.get("streamers", []) if x.get("obs")}
    for x in body.get("streamers") or []:
        if isinstance(x, dict) and not x.get("password") and x.get("hasPassword"):
            c = clean_streamer(x)
            x["password"] = saved.get(c["obs"], "") if c else ""


def clean_streamer(s):
    name = str(s.get("name", "")).strip()[:40]
    obs = str(s.get("obs", "")).strip().replace("ws://", "").rstrip("/")
    if obs and ":" not in obs:
        obs += ":4455"
    tt = tiktok.clean_user(s.get("tiktok", ""))
    if not obs and not tt:
        return None
    return {"name": name or tt or obs.split(":")[0], "obs": obs[:80],
            "password": str(s.get("password", ""))[:128] if obs else "", "tiktok": tt}


def build_config(body):
    streamers = []
    for s in (body.get("streamers") or [])[:8]:
        if isinstance(s, dict):
            c = clean_streamer(s)
            if c:
                streamers.append(c)
    return {
        "sleepIdle": bool(body.get("sleepIdle", True)),
        "weather": weather.clean_config(body.get("weather")),
        "nightshift": nightshift.clean_config(body.get("nightshift")),
        "streamers": streamers,
        "rev": int(time.time() * 1000),   # sign reloads itself when this changes
    }


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"      # the sign polls every 2 s: keep one connection open instead of making new ones
    timeout = 60
    wbufsize = 64 * 1024               # headers and body leave in one packet

    def _send(self, data, ctype, code=200, extra=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _json(self, obj, code=200):
        self._send(json.dumps(obj).encode(), "application/json", code)

    def _page(self, name):
        try:
            with open(os.path.join(ROOT, name), "rb") as f:
                data = f.read()
        except OSError:
            return self.send_error(404)
        self._send(data, "text/html; charset=utf-8",
                   extra=[("Content-Security-Policy", SIGN_CSP)] if name == "onair.html" else [("X-Frame-Options", "DENY")])

    def _theme_file(self, found):
        if not found:
            return self.send_error(404)
        # sandbox: even opened directly, a picture from a theme can't run anything
        self._send(found[0], found[1], extra=[("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; sandbox")])

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 <= n <= MAX_BODY:
            raise ValueError("too big")
        d = json.loads(self.rfile.read(n) or b"{}")
        if not isinstance(d, dict):
            raise ValueError("not an object")
        return d

    def _local(self):
        return self.client_address[0] in ("127.0.0.1", "::1")

    def _foreign(self):
        """True when some other website is trying to press our buttons through a visitor's browser."""
        o = self.headers.get("Origin")
        return bool(o) and urllib.parse.urlsplit(o).netloc.lower() != (self.headers.get("Host") or "").lower()

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path, _, query = self.path.partition("?")
        q = urllib.parse.parse_qs(query)
        if len(path) > 1:
            path = path.rstrip("/")
        if path in PAGES:
            return self._page(PAGES[path])
        if path == "/state":
            if "awake" in q and self._local():     # the sign reports in with the same request
                AWAKE["awake"], AWAKE["live"], AWAKE["t"] = q["awake"][0] != "0", q.get("live") == ["1"], time.time()
            s = dict(load_state())
            cfg = load_config()
            s["cfgRev"] = cfg["rev"]
            s["weatherNow"] = weather_now(cfg)
            s["tiktok"] = TT.live_map()
            s["theme"] = TH.state()
            s["signLive"] = AWAKE["live"] and time.time() - AWAKE["t"] < 30     # for mirrors (/view)
            try:
                s["uiRev"] = int(os.path.getmtime(os.path.join(ROOT, "onair.html")))
            except OSError:
                s["uiRev"] = 0
            return self._json(s)
        if path == "/api/config":
            c = load_config()
            return self._json(c if self._local() else public_config(c))
        if path == "/api/themes":
            return self._json(TH.view())
        if path == "/api/themes/preview":
            try:
                return self._theme_file(TH.read_installed(q.get("key", [""])[0], "preview.png"))
            except themes.ThemeError:
                return self.send_error(404)
        if path.startswith("/theme/"):
            first, _, rest = path[7:].partition("/")       # /theme/<revision>/file: the number only defeats caching
            return self._theme_file(TH.read_active(rest if first.isdigit() and rest else path[7:]))
        if path == "/api/tiktok":
            return self._json(TT.status())
        if path == "/weather":
            v = WX.view()
            return self._json({"ok": True, **v} if v else {"ok": False, "error": WX.error or "no data yet"})
        if path == "/api/zip":
            z = q.get("zip", [""])[0]
            try:
                return self._json({"ok": True, "place": weather.lookup_zip(z.strip())[2]})
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)})
            except Exception:
                return self._json({"ok": False, "error": "Can't reach the ZIP lookup service"})
        if path == "/awake":
            cfg = load_config()
            return self._json({"awake": AWAKE["awake"], "age": time.time() - AWAKE["t"], "sleepIdle": cfg["sleepIdle"],
                               "kelvin": PREVIEW["k"] if time.time() < PREVIEW["until"] else night_info(cfg)["kelvin"]})
        if path == "/api/brightness":
            return self._json(BL.view())
        if path == "/api/night":
            return self._json(night_info(load_config()))
        if path == "/net/status":
            return self._json(net_helper("status"))
        if path == "/net/scan":
            return self._json(net_helper("scan", timeout=60))
        self.send_error(404)

    def do_POST(self):
        path = self.path.split("?")[0]
        if self._foreign():
            self.close_connection = True
            return self._json({"error": "cross-site request refused"}, 403)
        try:
            body = self._body()
        except Exception:
            self.close_connection = True
            return self._json({"error": "bad request"}, 400)

        if path.startswith("/api/themes/"):
            key = str(body.get("key") or "")
            job = {"refresh": TH.refresh, "repo/add": lambda: TH.add_repo(body.get("repo")),
                   "repo/remove": lambda: TH.remove_repo(body.get("repo")), "install": lambda: TH.install(key),
                   "remove": lambda: TH.remove(key), "apply": lambda: TH.apply(key)}.get(path[12:])
            if not job:
                return self.send_error(404)
            try:
                return self._json(job())
            except themes.ThemeError as e:
                return self._json({"error": str(e)})
            except OSError as e:
                return self._json({"error": "The sign couldn't save that (%s)" % (e.strerror or "disk error")})

        if path == "/api/night/preview":     # show the warm colors for 10 s, then back to the real schedule
            try:
                k = max(nightshift.MIN_K, min(nightshift.NORMAL_K, int(body.get("kelvin", 3500))))
            except Exception:
                k = 3500
            PREVIEW["k"], PREVIEW["until"] = k, time.time() + 10
            return self._json({"ok": True, "kelvin": k, "seconds": 10})

        if path == "/api/brightness":        # live while the slider moves, remembered when it's let go
            try:
                return self._json(BL.set(body.get("percent"), save=bool(body.get("save"))))
            except (TypeError, ValueError):
                return self._json({"error": "bad request"}, 400)
            except (OSError, subprocess.SubprocessError) as e:
                return self._json({"ok": False, "error": str(e)})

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
            if self._local():                  # older copies of the sign page still report this way
                AWAKE["awake"], AWAKE["t"] = bool(body.get("awake", True)), time.time()
            return self._json({"ok": True})

        if path in ("/config", "/api/config"):
            keep_passwords(body, load_config())
            c = build_config(body)
            save_config(c)
            return self._json(c if self._local() else public_config(c))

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
    TT.start()
    BL.start()
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
