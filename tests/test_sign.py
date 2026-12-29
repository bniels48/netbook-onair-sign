#!/usr/bin/env python3
"""Run from anywhere:  python3 tests/test_sign.py      (needs only Python; nothing goes over the internet)"""
import hashlib
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for n in os.listdir(SRC):
    if n.endswith((".py", ".html")):
        shutil.copy(os.path.join(SRC, n), TMP)
sys.path.insert(0, TMP)
import server  # noqa: E402
import themes  # noqa: E402
import weather  # noqa: E402

FILES = {}


def pack(slug="someone/pack", css="#wx { color: red; }", version="1.0", tid="nice", extra=None):
    """Put a fake theme pack on our pretend GitHub."""
    base = "https://raw.githubusercontent.com/%s/HEAD/" % slug
    f = {"theme.css": css.encode(), "theme.json": b"{}"}
    f.update(extra or {})
    for n, d in f.items():
        FILES[base + "themes/%s/%s" % (tid, n)] = d
    FILES[base + "index.json"] = json.dumps({"format": 1, "name": "Pack", "themes": [{
        "id": tid, "name": "Nice", "version": version, "options": {"wallpaper": False, "icons": "line"},
        "files": [{"name": n, "sha256": hashlib.sha256(d).hexdigest()} for n, d in f.items()]}]}).encode()
    return base


def fake_fetch(url, limit):
    if url not in FILES:
        raise themes.ThemeError("Not found on GitHub")
    return FILES[url]


server.TH.fetch = fake_fetch
server.TH.pin = lambda slug, ref: ref
srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
PORT = srv.server_address[1]


def call(path, body=None, headers=None, method=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    c.request(method or ("GET" if body is None else "POST"), path, None if body is None else json.dumps(body), headers or {})
    r = c.getresponse()
    d = r.read()
    c.close()
    try:
        d = json.loads(d)
    except ValueError:
        pass
    return r.status, d, r


class Phone:
    """Pretend the request comes from another device."""
    def __enter__(self):
        self.old = server.Handler._local
        server.Handler._local = lambda s: False

    def __exit__(self, *a):
        server.Handler._local = self.old


class Pages(unittest.TestCase):
    def test_pages_and_private_files(self):
        for p in ("/", "/config", "/config/", "/network", "/themes", "/view", "/onair.html"):
            self.assertEqual(call(p)[0], 200, p)
        call("/api/config", {"streamers": []})
        for p in ("/config.json", "/config.json.bak", "/state.json", "/themes.json", "/server.py", "/themes/x", "/../server.py", "/theme/../themes.json", "/__pycache__"):
            self.assertEqual(call(p)[0], 404, p)

    def test_cross_site_requests_are_refused(self):
        self.assertEqual(call("/set", {"mode": "auto"}, {"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(call("/set", {"mode": "auto"}, {"Origin": "null"})[0], 403)
        self.assertEqual(call("/set", {"mode": "auto"}, {"Origin": "http://127.0.0.1:%d" % PORT})[0], 200)

    def test_keepalive(self):
        c = http.client.HTTPConnection("127.0.0.1", PORT)
        for p in ("/state?awake=1", "/nope", "/state?awake=0", "/api/themes"):
            c.request("GET", p)
            c.getresponse().read()
        self.assertFalse(call("/awake")[1]["awake"])
        with Phone():
            call("/state?awake=1")
        self.assertFalse(call("/awake")[1]["awake"], "a phone looking at the page must not wake the sign")

    def test_mirrors_follow_the_sign(self):
        call("/state?awake=1&live=1")
        with Phone():
            self.assertTrue(call("/state")[1]["signLive"])
            call("/state?awake=1&live=0")                 # a phone can't speak for the sign
            self.assertTrue(call("/state")[1]["signLive"])
        server.AWAKE["t"] -= 60                           # the sign went quiet
        self.assertFalse(call("/state")[1]["signLive"])
        call("/state?awake=1&live=0")

    def test_bad_bodies(self):
        self.assertEqual(call("/set", [1])[0], 400)
        self.assertEqual(call("/api/config", {"streamers": "zzz", "weather": 5, "nightshift": []})[0], 200)


class Config(unittest.TestCase):
    def test_passwords_stay_on_the_sign(self):
        s = {"name": "A", "obs": "10.0.0.5", "password": "hunter2"}
        with Phone():
            r = call("/api/config", {"streamers": [s, {"tiktok": "@Some.One"}]})[1]
            self.assertNotIn("hunter2", json.dumps(r))
            self.assertNotIn("hunter2", json.dumps(call("/api/config")[1]))
            self.assertTrue(r["streamers"][0]["hasPassword"])
            r["streamers"][0]["name"] = "B"
            call("/api/config", r)                                   # saved again with the blank password
        c = call("/api/config")[1]
        self.assertEqual((c["streamers"][0]["password"], c["streamers"][0]["name"]), ("hunter2", "B"))
        self.assertEqual(c["streamers"][1]["tiktok"], "some.one")
        with Phone():
            r["streamers"][0]["obs"] = "6.6.6.6:4455"                # someone points it at their own machine
            call("/api/config", r)
        self.assertEqual(call("/api/config")[1]["streamers"][0]["password"], "")

    def test_backup_after_a_crash(self):
        call("/api/config", {"streamers": [{"tiktok": "first"}]})
        call("/api/config", {"streamers": [{"tiktok": "second"}]})
        with open(server.CONFIG_FILE, "w"):
            pass                                                     # power cut left an empty file
        self.assertEqual(server.load_config()["streamers"][0]["tiktok"], "first")


class Themes(unittest.TestCase):
    def test_life_of_a_theme(self):
        base = pack(css='#wx { background: url("bg.png"); }', extra={"bg.png": b"png"})
        r = call("/api/themes/repo/add", {"repo": "https://github.com/someone/pack"})[1]
        self.assertEqual(r["repos"][-1]["themes"][0]["installed"], False)
        self.assertIn("already", call("/api/themes/repo/add", {"repo": "Someone/Pack"})[1]["error"])
        key = "someone/pack/nice"
        self.assertIn("Install", call("/api/themes/apply", {"key": key})[1]["error"])
        self.assertTrue(call("/api/themes/install", {"key": key})[1]["repos"][-1]["themes"][0]["installed"])
        before = call("/state")[1]["theme"]
        self.assertEqual(call("/api/themes/apply", {"key": key})[1]["active"], key)
        now = call("/state")[1]["theme"]
        self.assertEqual((now["icons"], now["wallpaper"]), ("line", False))
        self.assertNotEqual(now["rev"], before["rev"])
        self.assertIn(b"bg.png", call("/theme/theme.css")[1])
        self.assertEqual(call("/theme/bg.png")[1], b"png")
        self.assertEqual(call("/theme/%d/bg.png" % now["rev"])[1], b"png")
        self.assertEqual(call("/theme/1/2/bg.png")[0], 404)
        self.assertEqual(themes.Store(TMP).active, key, "survives a restart")
        pack(css="#wx { color: blue; }", version="1.1")
        self.assertTrue(call("/api/themes/refresh", {})[1]["repos"][-1]["themes"][0]["update"])
        call("/api/themes/install", {"key": key})
        self.assertIn(b"blue", call("/theme/theme.css")[1])
        FILES[base + "themes/nice/theme.css"] = b"tampered"
        self.assertIn("match", call("/api/themes/install", {"key": key})[1]["error"])
        self.assertIn(b"blue", call("/theme/theme.css")[1], "a failed update leaves the theme alone")
        call("/api/themes/repo/remove", {"repo": "someone/pack"})
        self.assertEqual(call("/state")[1]["theme"]["key"], key, "removing the repo keeps the theme")
        call("/api/themes/remove", {"key": key})
        self.assertEqual(call("/state")[1]["theme"]["key"], "")
        self.assertEqual(call("/theme/theme.css")[1], b"")

    def test_bad_css(self):
        ok = ["a{background:url(#g)}", "a{background:url('x.png')}", "@font-face{font-family:x;src:url(x.png)}", "/* see https://x.y */ a{}",
              "a{background:url(\"data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg'><g></g></svg>\")}"]
        bad = ["@import 'x.css';", "a{background:url(http://e.x/a)}", "a{background:url(//e.x/a)}", r"a{background:\75rl(http://e.x/a)}", r"a{background:u\72l(//e.x)}",
               "a{background:url(y.png)}", "a{background:url(../x.png)}", "a{background:image-set('http://e.x/a' 1x)}", "a{background:url(data:text/html,x)}",
               "a{background:u/**/rl(x)}</style>", r"@\69mport 'x'", "a{background:url(/set)}", "a{b:url(x.png}"]
        for c in ok:
            themes.check_css(c, {"x.png"})
        for c in bad:
            with self.assertRaises(themes.ThemeError, msg=c):
                themes.check_css(c, {"x.png"})

    def test_bad_names(self):
        for t in ("", "nope", "a/b/c", "../../x", "a/..", "https://evil.example/a/b", "a/b@../x", "a b/c"):
            with self.assertRaises(themes.ThemeError, msg=t):
                themes.parse_repo(t)
        self.assertEqual(themes.parse_repo("https://github.com/a/b.git"), ("a/b", "HEAD"))
        self.assertEqual(themes.parse_repo("a/b/tree/dev"), ("a/b", "dev"))
        for k in ("../../etc", "a/b/../c", "a/b/C", None, "a/b/c/d"):
            self.assertIn("error", call("/api/themes/install", {"key": k})[1], k)
        ix = themes.clean_index({"format": 1, "themes": [
            {"id": "x", "files": [{"name": n, "sha256": "0" * 64} for n in ("theme.json", "theme.css", "../evil.css")]}, {"id": "../x"}, 5]})
        self.assertEqual(ix["themes"], [])


class Brightness(unittest.TestCase):
    def test_slider(self):
        d = os.path.join(TMP, "bl", "panel")
        os.makedirs(d)
        for n, v in (("max_brightness", "3984375"), ("brightness", "3984375")):
            with open(os.path.join(d, n), "w") as f:
                f.write(v)
        level = lambda: int(open(os.path.join(d, "brightness")).read())
        server.BL.ec, server.BL.sys = False, os.path.join(TMP, "nothing")
        self.assertFalse(call("/api/brightness")[1]["ok"])
        server.BL.sys = os.path.join(TMP, "bl")
        self.assertEqual(call("/api/brightness")[1]["percent"], 100)
        call("/api/brightness", {"percent": 50})
        self.assertTrue(0.2 < level() / 3984375 < 0.3)
        self.assertFalse(os.path.exists(server.BL.file))
        self.assertEqual(call("/api/brightness", {"percent": -40, "save": True})[1]["percent"], 5)
        self.assertGreater(level(), 0, "never fully dark")
        call("/api/brightness", {"percent": 100})
        again = server.brightness.Backlight(TMP, server.BL.sys, controller=False)
        again.start()
        self.assertEqual(again.view()["percent"], 5, "back after a restart")
        self.assertEqual(call("/api/brightness", {"percent": "x"})[0], 400)
        server.BL.percent = None
        self.assertEqual(call("/api/brightness")[1]["percent"], 5, "read back from the panel")

    def test_aspire_one_controller(self):
        level, log = [9], []

        def run(*a):
            log.append(a)
            if a[0] == "set":
                level[0] = int(a[1])
            return level[0]
        b = server.brightness.Backlight(tempfile.mkdtemp(dir=TMP), controller=True, run=run)
        self.assertEqual(b.view(), {"ok": True, "percent": 100, "min": 10, "step": 10})
        for p, want in ((0, 0), (10, 0), (54, 4), (60, 5), (100, 9), (900, 9)):
            b.set(p)
            self.assertEqual(level[0], want, p)
        b.set(30, save=True)
        level[0] = 9
        b.start()
        self.assertEqual(level[0], 2)

        def broken(*a):
            raise OSError("no answer")
        b.run = broken
        self.assertEqual(b.view(), {"ok": False, "error": "no answer"})

    def test_helper_only_takes_levels(self):
        import subprocess
        for a in ([], ["set"], ["set", "10"], ["set", "-1"], ["set", "9", "1"], ["set", ""], ["get", "x"], ["set", "1"]):
            r = subprocess.run([sys.executable, os.path.join(SRC, "doorsign-backlight"), *a], capture_output=True)
            self.assertNotEqual(r.returncode, 0, a)


class Clock(unittest.TestCase):
    def test_windows_without_building_the_forecast(self):
        f = weather.Fetcher(lambda: {})
        self.assertFalse(f.active_now([]))
        import time
        f.raw, f.t = {"utc_offset_seconds": -21600}, time.time()
        w = [{"days": [0], "start": "09:00", "end": "17:00"}]
        self.assertTrue(f.active_now(w, 1798473600 + 6 * 3600 - 2 * 86400 * 0))    # Monday noon in Duluth
        self.assertFalse(f.active_now(w, 1798473600 + 14 * 3600))


if __name__ == "__main__":
    try:
        unittest.main(verbosity=1)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
