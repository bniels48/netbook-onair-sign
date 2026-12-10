#!/usr/bin/env python3
"""Runs inside the kiosk X session. Turns the screen (and backlight) off when the sign
has had nothing to show for a while, and back on the moment it does."""
import json, os, subprocess, sys, time, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nightshift

URL = "http://localhost/awake"
IDLE_BEFORE_SLEEP = 20   # seconds of "nothing to show" before the screen goes off (rides out page reloads)
STALE = 30               # no report from the page for this long -> assume trouble, keep the screen on

def xset(*a):
    subprocess.run(["xset", *a], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

xset("+dpms"); xset("dpms", "0", "0", "0")   # DPMS available, but no automatic timeouts
asleep, idle_since = False, None
applied_k, applied_t = None, 0.0     # white point last set (night shift) and when
target_k = nightshift.NORMAL_K


def set_white(force=False):
    global applied_k, applied_t
    now = time.time()
    if not force and applied_k is not None and abs(target_k - applied_k) < 25 and now - applied_t < 300:
        return
    try:
        nightshift.apply_kelvin(target_k)
        applied_k, applied_t = target_k, now
    except Exception:
        applied_t = now - 240     # try again in a minute


while True:
    try:
        d = json.load(urllib.request.urlopen(URL, timeout=3))
        want_on = d["awake"] or d["age"] > STALE or not d.get("sleepIdle", True)
        target_k = int(d.get("kelvin", nightshift.NORMAL_K))
    except Exception:
        want_on = True
    now = time.time()
    if want_on:
        idle_since = None
        if asleep:
            xset("dpms", "force", "on"); asleep = False
            set_white(force=True)     # some drivers forget the colour ramp across a blank
    else:
        idle_since = idle_since or now
        if not asleep and now - idle_since >= IDLE_BEFORE_SLEEP:
            xset("dpms", "force", "off"); asleep = True
    set_white()
    time.sleep(2)
