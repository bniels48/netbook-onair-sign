#!/usr/bin/env python3
"""Runs inside the kiosk X session. Turns the screen (and backlight) off when the sign
has had nothing to show for a while, and back on the moment it does."""
import json, subprocess, time, urllib.request

URL = "http://localhost/awake"
IDLE_BEFORE_SLEEP = 20   # seconds of "nothing to show" before the screen goes off (rides out page reloads)
STALE = 30               # no report from the page for this long -> assume trouble, keep the screen on

def xset(*a):
    subprocess.run(["xset", *a], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

xset("+dpms"); xset("dpms", "0", "0", "0")   # DPMS available, but no automatic timeouts
asleep, idle_since = False, None
while True:
    try:
        d = json.load(urllib.request.urlopen(URL, timeout=3))
        want_on = d["awake"] or d["age"] > STALE or not d.get("sleepIdle", True)
    except Exception:
        want_on = True
    now = time.time()
    if want_on:
        idle_since = None
        if asleep:
            xset("dpms", "force", "on"); asleep = False
    else:
        idle_since = idle_since or now
        if not asleep and now - idle_since >= IDLE_BEFORE_SLEEP:
            xset("dpms", "force", "off"); asleep = True
    time.sleep(2)
