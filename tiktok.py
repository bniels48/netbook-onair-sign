"""TikTok LIVE detection for the door sign.

Asks TikTok's public web endpoint whether a username is live (the same lookup
their own website makes).  It is unofficial, so it can break whenever TikTok
changes things; the sign keeps working from OBS either way.
"""
import json
import re
import threading
import time
import urllib.request

URL = "https://www.tiktok.com/api-live/user/room/?aid=1988&sourceType=54&uniqueId="
UA = "Mozilla/5.0 (X11; Linux i686; rv:128.0) Gecko/20100101 Firefox/128.0"
POLL_S = 60          # how often each username is checked
MISS_LIMIT = 2       # consecutive "not live" answers before the sign drops the live state
STALE_S = 300        # keep the last known answer this long when TikTok can't be reached
LIVE_STATUS = 2      # TikTok's room status for "live now" (4 = offline)


def clean_user(raw):
    u = str(raw or "").strip().lower().split("?")[0].rstrip("/")
    m = re.search(r"@([a-z0-9_.]+)", u)          # a pasted profile or live URL: take the @name
    u = m.group(1) if m else u.split("/")[-1].lstrip("@")
    return u if re.fullmatch(r"[a-z0-9_.]{2,24}", u) else ""


def parse(body):
    """-> (live: bool, since_ms: int|None) or None if the answer makes no sense."""
    try:
        d = json.loads(body)
    except Exception:
        return None
    if not isinstance(d, dict):
        return None
    data = d.get("data") or {}
    user = data.get("user") or {}
    room = data.get("liveRoom") or {}
    if d.get("message") == "user_not_found" or not user:
        return None
    st = room.get("status", user.get("status"))
    if st is None:
        return None
    live = st == LIVE_STATUS
    since = None
    try:
        if live and room.get("startTime"):
            since = int(room["startTime"]) * 1000
    except Exception:
        since = None
    return live, since


class Poller:
    def __init__(self, get_users):
        self.get_users = get_users
        self.lock = threading.Lock()
        self.st = {}         # user -> {"live","since","miss","ok","err"}

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def _fetch(self, user):
        req = urllib.request.Request(URL + user, headers={"User-Agent": UA, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read()

    def check(self, user):
        now = time.time()
        with self.lock:
            s = self.st.setdefault(user, {"live": False, "since": None, "miss": 0, "ok": 0, "err": ""})
        try:
            res = parse(self._fetch(user))
            if res is None:
                raise ValueError("unrecognised answer (user not found or TikTok changed)")
        except Exception as e:
            with self.lock:
                s["err"] = str(e)[:120]
                if now - s["ok"] > STALE_S:      # too long without an answer: don't claim live
                    s["live"], s["since"] = False, None
            return
        live, since = res
        with self.lock:
            s["ok"], s["err"] = now, ""
            if live:
                if not s["live"]:
                    s["since"] = since or int(now * 1000)
                s["live"], s["miss"] = True, 0
            else:
                s["miss"] += 1
                if s["miss"] >= MISS_LIMIT or not s["live"]:
                    s["live"], s["since"] = False, None

    def _loop(self):
        while True:
            try:
                users = list(self.get_users())
            except Exception:
                users = []
            for u in users:
                self.check(u)
                time.sleep(2)
            with self.lock:
                for gone in [k for k in self.st if k not in users]:
                    del self.st[gone]
            time.sleep(POLL_S)

    def live_map(self):
        with self.lock:
            return {u: s["since"] for u, s in self.st.items() if s["live"]}

    def status(self):
        with self.lock:
            return {u: {"live": s["live"], "err": s["err"]} for u, s in self.st.items()}
