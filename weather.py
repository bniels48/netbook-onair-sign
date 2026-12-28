"""Weather for the door sign: ZIP lookup, background fetcher, the "what to wear" advice,
the one-line summary, and the "when should the weather show" schedule.

Data: Open-Meteo (https://open-meteo.com, free, no key) and zippopotam.us (ZIP -> lat/lon). US units.
"""
import calendar
import copy
import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

ZIP_RE = re.compile(r"^\d{5}$")
UA = {"User-Agent": "netbook-onair-sign"}
STALE_AFTER = 3 * 3600          # stop showing weather if the data is older than this
REFRESH_EVERY = 15 * 60
RETRY_AFTER = 45
TOMORROW_AFTER_HOUR = 20        # after 8 PM the summary and gear look at tomorrow instead

DEFAULT_WEATHER = {
    "enabled": False,
    "zip": "",
    "units": "F",
    "moon": True,
    "sun": True,
    "anim": True,
    "hourly": True,
    "facing": 219,                  # compass heading you face when looking at the sign (degrees)
    "aurora": True,
    "windows": [],                  # no windows = show the weather at all times
}

NAMES = {
    0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 48: "Freezing fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
    71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Rain showers", 81: "Rain showers", 82: "Heavy showers", 85: "Snow showers", 86: "Heavy snow showers",
    95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Thunderstorm with hail",
}


def kind(code):
    """Icon family for a WMO weather code."""
    if code in (0, 1):
        return "clear"
    if code == 2:
        return "partly"
    if code == 3:
        return "cloud"
    if code in (45, 48):
        return "fog"
    if code in (56, 57, 66, 67):
        return "sleet"
    if 51 <= code <= 65 or 80 <= code <= 82:
        return "rain"
    if 71 <= code <= 77 or code in (85, 86):
        return "snow"
    if code >= 95:
        return "storm"
    return "cloud"


# ---------------- settings ----------------
def _hhmm(v, default):
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(v or "").strip())
    return "%02d:%s" % (int(m.group(1)), m.group(2)) if m else default


def _facing(v):
    try:
        return int(round(float(v))) % 360
    except (TypeError, ValueError):
        return 219


def clean_config(w):
    """Validate the weather settings that came from the config page."""
    w = w if isinstance(w, dict) else {}
    z = re.sub(r"\D", "", str(w.get("zip", "")))[:5]
    windows = []
    for x in (w.get("windows") or [])[:8]:
        if not isinstance(x, dict):
            continue
        days = sorted({int(d) for d in (x.get("days") or []) if str(d).isdigit() and 0 <= int(d) <= 6})
        if not days:
            continue
        windows.append({"days": days, "start": _hhmm(x.get("start"), "06:00"), "end": _hhmm(x.get("end"), "22:00")})
    units = "C" if str(w.get("units", "F")).upper() == "C" else "F"
    return {"enabled": bool(w.get("enabled", False)), "zip": z if ZIP_RE.match(z) else "", "units": units,
            "moon": bool(w.get("moon", True)), "sun": bool(w.get("sun", True)), "anim": bool(w.get("anim", True)), "hourly": bool(w.get("hourly", True)), "facing": _facing(w.get("facing")), "aurora": bool(w.get("aurora", True)), "windows": windows}


def _mins(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def in_window(windows, now_local):
    """Is `now_local` (a naive datetime in the sign's local time) inside any display window?
    Days are 0=Monday..6=Sunday. A window whose end is before its start runs past midnight
    (the after-midnight part belongs to the day the window started). Start == end means all day.
    No windows at all means no schedule, so the weather shows at all times."""
    if not windows:
        return True
    wd, t = now_local.weekday(), now_local.hour * 60 + now_local.minute
    for w in windows or []:
        s, e, days = _mins(w["start"]), _mins(w["end"]), w["days"]
        if s < e:
            if wd in days and s <= t < e:
                return True
        elif s > e:
            if (wd in days and t >= s) or (((wd - 1) % 7) in days and t < e):
                return True
        elif wd in days:
            return True
    return False


# ---------------- advice ----------------
def advise(hi, feels_min, feels_now, snow_in, precip_in, pop, gust, codes):
    """What to bring: any of snowsuit | coat | boots | umbrella."""
    gear = []
    blizzard = snow_in >= 2 and gust >= 35
    extreme = feels_min <= -10 or hi <= 10
    if extreme or blizzard or snow_in >= 6:
        gear.append("snowsuit")
    elif hi < 60 or feels_now < 50:
        gear.append("coat")
    if snow_in >= 0.5 or any(kind(c) == "sleet" for c in codes):
        gear.append("boots")
    rain_in = max(0.0, precip_in - snow_in / 10.0)
    if any(kind(c) == "storm" for c in codes) or (pop >= 40 and rain_in >= 0.02):
        gear.append("umbrella")
    return gear


def temp_word(hi):
    for limit, word in ((0, "Bitter cold"), (15, "Frigid"), (28, "Very cold"), (40, "Cold"),
                        (52, "Chilly"), (64, "Cool"), (74, "Mild"), (84, "Warm"), (94, "Hot")):
        if hi <= limit:
            return word
    return "Very hot"


def _when(hour, tomorrow):
    pre = "tomorrow" if tomorrow else "this"
    if hour < 5 or hour >= 21:
        return "tomorrow night" if tomorrow else "tonight"
    if hour < 12:
        return pre + " morning"
    if hour < 17:
        return pre + " afternoon"
    return pre + " evening"


def summarize(hi, day_code, rest, snow_in, gust, tomorrow, is_day, metric=False):
    """rest = [(hour, probability, weather_code)] for the hours still to come in the focus day."""
    k = kind(day_code)
    if k == "clear":
        sky = "sunny" if (is_day or tomorrow) else "clear"
    elif k == "partly":
        sky = "partly cloudy"
    elif k == "fog":
        sky = "foggy"
    else:
        sky = "cloudy"
    out = "%s and %s" % (temp_word(hi), sky)

    maxp = max([p for _, p, _ in rest] or [0])
    if maxp >= 30:
        first = next(r for r in rest if r[1] >= 30)
        pk = kind(first[2])
        if pk not in ("rain", "snow", "sleet", "storm"):
            pk = k if k in ("rain", "snow", "sleet", "storm") else ("snow" if hi <= 32 else "rain")
        noun = {"rain": "rain", "snow": "snow", "sleet": "freezing rain", "storm": "thunderstorms"}[pk]
        phrase = "%s %s %s" % (noun, "likely" if maxp >= 50 else "possible", _when(first[0], tomorrow))
        if pk == "snow" and snow_in >= 1:
            if metric:
                phrase += ", around %d cm" % round(snow_in * 2.54)
            else:
                n = int(round(snow_in))
                phrase += ", around %d inch%s" % (n, "" if n == 1 else "es")
        out += ", with " + phrase
    out += "."
    if gust >= 25:
        out += " %s, gusts to %d %s." % ("Very windy" if gust >= 35 else "Windy",
                                         round(gust * 1.609) if metric else round(gust), "km/h" if metric else "mph")
    return out


def _clock(iso):
    try:
        d = datetime.strptime(iso, "%Y-%m-%dT%H:%M")
        return d.strftime("%I:%M %p").lstrip("0")
    except Exception:
        return ""


def _local_time(ts, offset):
    """The sign's wall-clock time as a naive datetime, from the forecast's UTC offset."""
    return datetime(1970, 1, 1) + timedelta(seconds=ts + offset)


def make_view(raw, place, zip_code, now_ts, fetched, units="F"):
    """Turn the raw Open-Meteo answer into what the sign shows. Cheap, so it runs on every request."""
    metric = units == "C"
    T = (lambda f: round((f - 32) * 5 / 9)) if metric else (lambda f: round(f))   # the numbers shown
    off = raw.get("utc_offset_seconds", 0)
    now = _local_time(now_ts, off)
    tomorrow = now.hour >= TOMORROW_AFTER_HOUR
    i = 1 if tomorrow else 0
    c, d, h = raw["current"], raw["daily"], raw["hourly"]

    day = d["time"][i]
    rest = []
    codes = []
    for n, tstr in enumerate(h["time"]):
        if tstr[:10] != day:
            continue
        hr = int(tstr[11:13])
        if not tomorrow and hr < now.hour:
            continue
        p = h["precipitation_probability"][n] or 0
        wc = h["weather_code"][n] or 0
        rest.append((hr, p, wc))
        codes.append(wc)
    pop = max([p for _, p, _ in rest] or [d["precipitation_probability_max"][i] or 0])

    hi, lo = d["temperature_2m_max"][i], d["temperature_2m_min"][i]
    snow_in = d["snowfall_sum"][i] or 0.0
    gust = d["wind_gusts_10m_max"][i] or 0.0
    gear = advise(hi, d["apparent_temperature_min"][i], c["apparent_temperature"], snow_in,
                  d["precipitation_sum"][i] or 0.0, pop, gust, codes or [d["weather_code"][i]])
    baro = barometer(c, h, metric)
    summary = summarize(hi, d["weather_code"][i], rest, snow_in, gust, tomorrow, bool(c.get("is_day", 1)), metric)
    if baro and baro["trend"] == "rapid-falling" and not tomorrow:
        summary += " The barometer is dropping fast."
    elif baro and baro["trend"] == "rapid-rising" and not tomorrow:
        summary += " The barometer is climbing fast."

    days = []
    for j in range(1, min(8, len(d["time"]))):
        code = d["weather_code"][j]
        days.append({
            "dow": (lambda t: "%s %d" % (t.strftime("%a"), t.day))(datetime.strptime(d["time"][j], "%Y-%m-%d")),
            "kind": kind(code), "name": NAMES.get(code, ""),
            "hi": T(d["temperature_2m_max"][j]), "lo": T(d["temperature_2m_min"][j]),
            "pop": d["precipitation_probability_max"][j] or 0,
        })
    code = c["weather_code"]
    return {
        "place": place, "zip": zip_code, "fetched": fetched, "now": now.strftime("%Y-%m-%dT%H:%M"),
        "label": "Tomorrow" if tomorrow else "Today",
        "units": {"temp": units if metric else "F", "wind": "km/h" if metric else "mph"},
        "current": {"temp": T(c["temperature_2m"]), "feels": T(c["apparent_temperature"]),
                    "kind": kind(code), "name": NAMES.get(code, ""), "isDay": bool(c.get("is_day", 1)),
                    "intensity": intensity(code), "daypart": daypart(d["sunrise"][0], d["sunset"][0], now),
                    "wind": round(c["wind_speed_10m"] * 1.609) if metric else round(c["wind_speed_10m"]), "windDir": (round(c["wind_direction_10m"]) % 360) if c.get("wind_direction_10m") is not None else None,
                    "humidity": c.get("relative_humidity_2m"), "baro": baro},
        "hi": T(hi), "lo": T(lo), "summary": summary, "gear": gear, "days": days,
        "hours": hourly_view(c, h, T),
        "sunrise": _clock(d["sunrise"][i]), "sunset": _clock(d["sunset"][i]),
        "sun": sun_view(d["sunrise"][i], d["sunset"][i], now),
    }


def hourly_view(c, h, T, count=7):
    """The next few hours, starting with the current one: label, icon kind, temperature and chance of precipitation."""
    try:
        n = h["time"].index(str(c["time"])[:13] + ":00")
    except Exception:
        return None
    out = []
    for k in range(count):
        j = n + k
        if j >= len(h["time"]):
            break
        try:
            hr = int(h["time"][j][11:13])
            label = "Now" if k == 0 else "%d %s" % ((hr % 12) or 12, "AM" if hr < 12 else "PM")
            out.append({"label": label, "kind": kind(h["weather_code"][j] or 0), "isDay": bool(h["is_day"][j]),
                        "temp": T(h["temperature_2m"][j]), "pop": h["precipitation_probability"][j] or 0})
        except Exception:
            break
    return out or None


def barometer(c, h, metric):
    """Sea-level pressure now plus its 3-hour trend, from Open-Meteo's current value and past hours."""
    try:
        p = float(c["pressure_msl"])
    except Exception:
        return None
    change = None
    try:
        t = str(c["time"])[:13] + ":00"
        n = h["time"].index(t)
        for back in (3, 2, 1):
            if n - back >= 0 and h["pressure_msl"][n - back] is not None:
                change = (p - float(h["pressure_msl"][n - back])) * 3.0 / back      # hPa per 3 hours
                break
    except Exception:
        pass
    trend = None
    if change is not None:
        a = abs(change)
        trend = "steady" if a < 1.0 else ("rapid-" if a >= 6.0 else "") + ("rising" if change > 0 else "falling")
    return {"value": ("%.2f" % (p * 0.02953)) if not metric else str(round(p)), "unit": "hPa" if metric else "inHg",
            "trend": trend, "hpa": round(p, 1), "change": None if change is None else round(change, 1)}


def intensity(code):
    """0 light, 1 moderate, 2 heavy: how many drops or flakes the background draws."""
    if code in (65, 67, 75, 82, 86, 99, 96):
        return 2
    if code in (63, 73, 81, 85, 95, 57, 66):
        return 1
    return 0


def daypart(rise_iso, set_iso, now):
    """night / dawn / day / dusk for the wallpaper: dawn and dusk are about 40 minutes either side of sunrise and sunset."""
    try:
        r = datetime.strptime(rise_iso, "%Y-%m-%dT%H:%M")
        s = datetime.strptime(set_iso, "%Y-%m-%dT%H:%M")
    except Exception:
        return "day"
    m = lambda a: abs((now - a).total_seconds()) / 60.0
    if m(r) <= 40:
        return "dawn"
    if m(s) <= 40:
        return "dusk"
    return "day" if r < now < s else "night"


def sun_view(rise_iso, set_iso, now):
    """Sunrise, sunset and day length for the focus day, plus a hint of what comes next."""
    try:
        r = datetime.strptime(rise_iso, "%Y-%m-%dT%H:%M")
        s = datetime.strptime(set_iso, "%Y-%m-%dT%H:%M")
    except Exception:
        return None
    mins = int((s - r).total_seconds() // 60)
    if now < r:
        nxt = "Sunrise in " + _span(int((r - now).total_seconds() // 60))
    elif now < s:
        nxt = "Sunset in " + _span(int((s - now).total_seconds() // 60))
    else:
        nxt = ""
    return {"rise": _clock(rise_iso), "set": _clock(set_iso), "daylight": _span(mins), "next": nxt}


def _span(mins):
    h, m = divmod(max(0, mins), 60)
    return ("%dh %02dm" % (h, m)) if h else ("%d min" % m)


# ---------------- moon ----------------
SYNODIC = 29.530588853                                   # days from new moon to new moon
NEW_MOON_REF = calendar.timegm((2000, 1, 6, 18, 14, 0))   # a known new moon (UTC)


def moon_info(now_ts):
    """Phase of the moon from the mean lunar cycle (good to roughly half a day, plenty for a door sign)."""
    frac = (((now_ts - NEW_MOON_REF) / 86400.0) % SYNODIC) / SYNODIC          # 0 new, 0.5 full
    illum = (1 - math.cos(2 * math.pi * frac)) / 2
    name = "New moon"
    for limit, label in ((0.03, "New moon"), (0.22, "Waxing crescent"), (0.28, "First quarter"),
                         (0.47, "Waxing gibbous"), (0.53, "Full moon"), (0.72, "Waning gibbous"),
                         (0.78, "Last quarter"), (0.97, "Waning crescent"), (1.01, "New moon")):
        if frac < limit:
            name = label
            break
    to_full = ((0.5 - frac) % 1.0) * SYNODIC
    to_new = ((1.0 - frac) % 1.0) * SYNODIC
    event, d = ("Full moon", to_full) if to_full <= to_new else ("New moon", to_new)
    n = int(round(d))
    when = "today" if n == 0 else "tomorrow" if n == 1 else "in %d days" % n
    return {"name": name, "illum": int(round(illum * 100)), "frac": round(frac, 4), "next": "%s %s" % (event, when)}


# ---------------- northern lights ----------------
# NOAA's Kp index (0-9) says how far south the aurora reaches. Where that is depends on your
# *geomagnetic* latitude, so we convert the ZIP's location and compare it with the oval's edge.
KP_NOW = "https://services.swpc.noaa.gov/json/planetary_k_index_1m.json"
KP_FORECAST = "https://services.swpc.noaa.gov/products/noaa-planetary-k-index-forecast.json"
POLE = (math.radians(80.65), math.radians(-72.68))        # geomagnetic north pole (dipole approximation)
GREEN_MARGIN = -1.0       # oval edge within 1 degree of you or south of you: should be visible
YELLOW_MARGIN = -4.5      # oval edge up to 4.5 degrees north of you: faint, low on the northern horizon
AURORA_LABELS = {"red": "Not visible", "yellow": "Faint, low in the north", "green": "Should be visible"}
KP_STALE_AFTER = 30 * 60


def geomag_lat(lat, lon):
    p, l = math.radians(lat), math.radians(lon)
    s = math.sin(p) * math.sin(POLE[0]) + math.cos(p) * math.cos(POLE[0]) * math.cos(l - POLE[1])
    return math.degrees(math.asin(max(-1.0, min(1.0, s))))


def aurora_level(kp, glat):
    edge = 66.5 - 2.1 * kp           # geomagnetic latitude of the oval's equatorward edge at this Kp
    m = glat - edge
    return "green" if m >= GREEN_MARGIN else "yellow" if m >= YELLOW_MARGIN else "red"


def _utc(tag):
    return calendar.timegm(time.strptime(tag, "%Y-%m-%dT%H:%M:%S"))


def aurora_view(kp_now, forecast, now_ts, lat, lon):
    """forecast = NOAA's 3-hour rows [{time_tag (UTC, start of the 3 hours), kp}]."""
    glat = geomag_lat(lat, lon)
    peak = kp_now
    for r in forecast or []:
        try:
            start = _utc(r["time_tag"])
            if start + 10800 > now_ts and start <= now_ts + 86400:
                peak = max(peak, float(r["kp"]))
        except Exception:
            continue
    level, plevel = aurora_level(kp_now, glat), aurora_level(peak, glat)
    return {"ok": True, "kp": round(kp_now, 1), "level": level, "label": AURORA_LABELS[level],
            "peak": round(peak, 1), "peakLevel": plevel, "glat": round(glat, 1)}


# ---------------- network ----------------
def http_json(url, timeout=15):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def lookup_zip(z):
    """ZIP -> (lat, lon, "Duluth, MN"). Raises ValueError for an unknown ZIP, OSError when offline."""
    if not ZIP_RE.match(z or ""):
        raise ValueError("Enter a 5-digit US ZIP code")
    try:
        d = http_json("https://api.zippopotam.us/us/" + z)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise ValueError("ZIP code not found")
        raise
    p = d["places"][0]
    return float(p["latitude"]), float(p["longitude"]), "%s, %s" % (p["place name"], p["state abbreviation"])


FORECAST = ("https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s"
            "&current=temperature_2m,apparent_temperature,weather_code,wind_speed_10m,is_day,relative_humidity_2m,pressure_msl,wind_direction_10m"
            "&daily=weather_code,temperature_2m_max,temperature_2m_min,apparent_temperature_min,"
            "precipitation_probability_max,precipitation_sum,snowfall_sum,wind_gusts_10m_max,sunrise,sunset"
            "&hourly=precipitation_probability,weather_code,pressure_msl,temperature_2m,is_day&past_hours=6"
            "&temperature_unit=fahrenheit&wind_speed_unit=mph&precipitation_unit=inch&timezone=auto&forecast_days=8")


class Fetcher(threading.Thread):
    """Keeps the latest forecast for the configured ZIP, refreshed every 15 minutes."""

    def __init__(self, get_config, cache_path=None):
        super().__init__(daemon=True)
        self.get_config = get_config
        self.cache_path = cache_path
        self.zip = None
        self.raw = None
        self.place = ""
        self.t = 0.0
        self.error = None
        self.geo = {}
        self.next_try = 0.0
        self.kp_now = None
        self.kp_fc = []
        self.kp_t = 0.0
        self.next_kp = 0.0
        self.load_cache()

    # -- remember the last good data across restarts, so a reboot never blanks the sign --
    def load_cache(self):
        if not self.cache_path:
            return
        try:
            with open(self.cache_path) as f:
                c = json.load(f)
            for z, g in (c.get("geo") or {}).items():
                self.geo[str(z)] = (float(g[0]), float(g[1]), str(g[2]))
            raw = c.get("raw")
            if isinstance(raw, dict) and "current" in raw and "daily" in raw:
                self.zip, self.raw, self.place, self.t = str(c["zip"]), raw, str(c["place"]), float(c["t"])
                self.next_try = self.t + REFRESH_EVERY if c.get("fmt") == FORECAST else 0.0   # request changed: refresh now, keep showing the old data meanwhile
            if isinstance(c.get("kp_now"), (int, float)):
                self.kp_now, self.kp_fc, self.kp_t = float(c["kp_now"]), list(c.get("kp_fc") or []), float(c.get("kp_t", 0))
        except Exception:
            pass

    def save_cache(self):
        if not self.cache_path:
            return
        try:
            tmp = self.cache_path + ".tmp"
            with open(tmp, "w") as f:
                json.dump({"fmt": FORECAST, "zip": self.zip, "raw": self.raw, "place": self.place, "t": self.t,
                           "geo": {z: list(g) for z, g in self.geo.items()},
                           "kp_now": self.kp_now, "kp_fc": self.kp_fc, "kp_t": self.kp_t}, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.cache_path)
        except Exception:
            pass

    def run(self):
        while True:
            try:
                self.tick()
            except Exception as e:           # offline, API hiccup: keep the old data, try again soon
                self.error = str(e)[:120]
                self.next_try = time.time() + RETRY_AFTER
            try:
                self.space_tick()
            except Exception:
                self.next_kp = time.time() + RETRY_AFTER
            try:
                self.geo_tick()
            except Exception:
                pass
            time.sleep(15)

    def geo_tick(self):
        """Night shift needs the ZIP's location even when the weather display is off."""
        cfg = self.get_config()
        z = (cfg.get("weather") or {}).get("zip")
        if (cfg.get("nightshift") or {}).get("enabled") and z and z not in self.geo:
            self.geo[z] = lookup_zip(z)
            self.save_cache()

    def tick(self):
        w = self.get_config()["weather"]
        if not w["enabled"] or not w["zip"]:
            return
        if w["zip"] != self.zip:
            self.zip, self.raw, self.next_try = w["zip"], None, 0.0
        if time.time() < self.next_try:
            return
        if w["zip"] not in self.geo:
            self.geo[w["zip"]] = lookup_zip(w["zip"])
        lat, lon, place = self.geo[w["zip"]]
        raw = http_json(FORECAST % (lat, lon), timeout=20)
        self.raw, self.place, self.t, self.error = raw, place, time.time(), None
        self.next_try = time.time() + REFRESH_EVERY
        self.save_cache()

    def space_tick(self):
        """Northern lights data (NOAA), refreshed every 5 minutes while that display is on."""
        w = self.get_config()["weather"]
        if not (w["enabled"] and w.get("aurora", True) and w["zip"]) or w["zip"] not in self.geo:
            return
        if time.time() < self.next_kp:
            return
        vals = []
        try:
            rows = http_json(KP_NOW)
            vals = [r["estimated_kp"] for r in rows[-5:] if isinstance(r.get("estimated_kp"), (int, float))]
        except Exception:
            pass
        fc = []
        try:
            fc = http_json(KP_FORECAST)
        except Exception:
            pass
        now = None
        if vals:
            now = sum(vals) / len(vals)
        else:                                  # fall back to the newest 3-hour reading
            seen = [r for r in fc if r.get("observed") in ("observed", "estimated") and _utc(r["time_tag"]) <= time.time()]
            if seen:
                now = float(seen[-1]["kp"])
        if now is None:
            raise OSError("no Kp data")
        self.kp_now, self.kp_fc, self.kp_t = now, fc, time.time()
        self.next_kp = time.time() + 5 * 60        # goes to disk with the next forecast, to spare the drive

    def view(self, now_ts=None):
        now_ts = now_ts or time.time()
        if not self.raw or time.time() - self.t > STALE_AFTER:
            return None
        w = self.get_config()["weather"]
        v = make_view(self.raw, self.place, self.zip, now_ts, self.t, w.get("units", "F"))
        v["anim"] = bool(w.get("anim", True))
        v["facing"] = _facing(w.get("facing"))
        if not w.get("hourly", True):
            v["hours"] = None
        if not w.get("sun", True):
            v["sun"] = None
        if w.get("moon", True):
            v["moon"] = moon_info(now_ts)
        if w.get("aurora", True):
            geo = self.geo.get(self.zip)
            if geo and self.kp_now is not None and time.time() - self.kp_t < KP_STALE_AFTER:
                v["aurora"] = aurora_view(self.kp_now, self.kp_fc, now_ts, geo[0], geo[1])
            else:
                v["aurora"] = {"ok": False}
        return v

    def active_now(self, windows, now_ts=None):
        """True when weather should be on screen right now (enabled, fresh data, inside a window)."""
        # asked every 2 s, so only look at the clock; building the whole forecast here cost the Atom real CPU time
        if not self.raw or time.time() - self.t > STALE_AFTER:
            return False
        return in_window(windows, _local_time(now_ts or time.time(), self.raw.get("utc_offset_seconds", 0)))


def default_weather():
    return copy.deepcopy(DEFAULT_WEATHER)
