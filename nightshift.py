#!/usr/bin/env python3
"""Night shift: warms the screen's white point after sunset, back to normal by sunrise.

Pure math (sun position, colour temperature) plus one function, apply_kelvin(), that
sets per-channel gamma ramps through X RandR using ctypes (no extra packages needed).
A plain gamma change can't do this: it leaves pure white at full blue, so the white
point wouldn't move. Scaling each channel's ramp does."""
import math

NORMAL_K = 6500
MIN_K = 1000
STRENGTHS = {"mild": 4500, "medium": 3500, "strong": 3000, "extreme": 2500}
SUNSET_EL = -0.833          # sun's centre this far below the horizon = sunset/sunrise
FULL_EL = -6.0              # end of civil twilight: fully warm by here (about 35-40 min after sunset)


def default_night():
    return {"enabled": False, "kelvin": 3500}


def clean_config(n):
    d = default_night()
    if isinstance(n, dict):
        d["enabled"] = bool(n.get("enabled", False))
        try:
            k = int(n.get("kelvin", 3500))
        except Exception:
            k = 3500
        d["kelvin"] = max(MIN_K, min(NORMAL_K, k))
    return d


def solar_elevation(ts, lat, lon):
    """Sun's elevation in degrees above the horizon (NOAA low-precision formulas). lon east-positive."""
    jd = ts / 86400.0 + 2440587.5
    T = (jd - 2451545.0) / 36525.0
    rad = math.radians
    L0 = (280.46646 + T * (36000.76983 + 0.0003032 * T)) % 360
    M = 357.52911 + T * (35999.05029 - 0.0001537 * T)
    e = 0.016708634 - T * (0.000042037 + 0.0000001267 * T)
    C = (math.sin(rad(M)) * (1.914602 - T * (0.004817 + 0.000014 * T))
         + math.sin(rad(2 * M)) * (0.019993 - 0.000101 * T) + math.sin(rad(3 * M)) * 0.000289)
    true_long = L0 + C
    omega = 125.04 - 1934.136 * T
    lam = true_long - 0.00569 - 0.00478 * math.sin(rad(omega))
    eps0 = 23 + (26 + (21.448 - T * (46.815 + T * (0.00059 - T * 0.001813))) / 60) / 60
    eps = eps0 + 0.00256 * math.cos(rad(omega))
    decl = math.asin(math.sin(rad(eps)) * math.sin(rad(lam)))
    y = math.tan(rad(eps / 2)) ** 2
    eqt = 4 * math.degrees(y * math.sin(rad(2 * L0)) - 2 * e * math.sin(rad(M))
                           + 4 * e * y * math.sin(rad(M)) * math.cos(rad(2 * L0))
                           - 0.5 * y * y * math.sin(rad(4 * L0)) - 1.25 * e * e * math.sin(rad(2 * M)))
    minutes = (ts % 86400) / 60.0
    tst = (minutes + eqt + 4 * lon) % 1440
    ha = rad(tst / 4 - 180)
    cz = (math.sin(rad(lat)) * math.sin(decl) + math.cos(rad(lat)) * math.cos(decl) * math.cos(ha))
    return 90 - math.degrees(math.acos(max(-1, min(1, cz))))


def night_factor(elev):
    """0 = daytime (normal colours), 1 = fully night. Ramps between sunset and end of civil twilight."""
    return max(0.0, min(1.0, (SUNSET_EL - elev) / (SUNSET_EL - FULL_EL)))


def kelvin_now(ts, lat, lon, night_k):
    f = night_factor(solar_elevation(ts, lat, lon))
    k = NORMAL_K + (night_k - NORMAL_K) * f
    return int(round(k / 25.0) * 25), f


def _raw_rgb(k):
    t = max(1000, min(40000, k)) / 100.0
    r = 255 if t <= 66 else 329.698727446 * (t - 60) ** -0.1332047592
    g = (99.4708025861 * math.log(t) - 161.1195681661) if t <= 66 else 288.1221695283 * (t - 60) ** -0.0755148492
    b = 255 if t >= 66 else (0 if t <= 19 else 138.5177312231 * math.log(t - 10) - 305.0447927307)
    return [max(0.0, min(255.0, c)) for c in (r, g, b)]


def kelvin_rgb(k):
    """Per-channel multipliers (0..1) so that 6500K is exactly untouched (1,1,1)."""
    ref = _raw_rgb(NORMAL_K)
    raw = _raw_rgb(k)
    return tuple(min(1.0, raw[i] / ref[i]) for i in range(3))


# ---------- X11 / RandR through ctypes (only used on the netbook) ----------
_keep = []


def apply_kelvin(k):
    """Set the white point on every active display. Returns the number of displays changed."""
    import ctypes
    from ctypes import c_int, c_uint, c_ulong, c_ushort, c_void_p, POINTER, Structure, CFUNCTYPE
    x11 = ctypes.CDLL("libX11.so.6")
    xr = ctypes.CDLL("libXrandr.so.2")

    class Res(Structure):
        _fields_ = [("timestamp", c_ulong), ("configTimestamp", c_ulong), ("ncrtc", c_int),
                    ("crtcs", POINTER(c_ulong))]

    class Crtc(Structure):
        _fields_ = [("timestamp", c_ulong), ("x", c_int), ("y", c_int), ("width", c_uint),
                    ("height", c_uint), ("mode", c_ulong)]

    class Gamma(Structure):
        _fields_ = [("size", c_int), ("red", POINTER(c_ushort)), ("green", POINTER(c_ushort)),
                    ("blue", POINTER(c_ushort))]

    x11.XOpenDisplay.restype = c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XDefaultRootWindow.restype = c_ulong
    x11.XDefaultRootWindow.argtypes = [c_void_p]
    x11.XSync.argtypes = [c_void_p, c_int]
    x11.XCloseDisplay.argtypes = [c_void_p]
    handler_t = CFUNCTYPE(c_int, c_void_p, c_void_p)
    handler = handler_t(lambda d, e: 0)      # an X error must never kill the watcher
    _keep.append(handler)
    x11.XSetErrorHandler.argtypes = [handler_t]
    x11.XSetErrorHandler(handler)
    xr.XRRGetScreenResourcesCurrent.restype = POINTER(Res)
    xr.XRRGetScreenResourcesCurrent.argtypes = [c_void_p, c_ulong]
    xr.XRRFreeScreenResources.argtypes = [POINTER(Res)]
    xr.XRRGetCrtcInfo.restype = POINTER(Crtc)
    xr.XRRGetCrtcInfo.argtypes = [c_void_p, POINTER(Res), c_ulong]
    xr.XRRFreeCrtcInfo.argtypes = [POINTER(Crtc)]
    xr.XRRGetCrtcGammaSize.restype = c_int
    xr.XRRGetCrtcGammaSize.argtypes = [c_void_p, c_ulong]
    xr.XRRAllocGamma.restype = POINTER(Gamma)
    xr.XRRAllocGamma.argtypes = [c_int]
    xr.XRRSetCrtcGamma.argtypes = [c_void_p, c_ulong, POINTER(Gamma)]
    xr.XRRFreeGamma.argtypes = [POINTER(Gamma)]

    dpy = x11.XOpenDisplay(None)
    if not dpy:
        raise RuntimeError("no X display")
    done = 0
    try:
        mult = kelvin_rgb(k)
        res = xr.XRRGetScreenResourcesCurrent(dpy, x11.XDefaultRootWindow(dpy))
        if not res:
            raise RuntimeError("no RandR")
        for i in range(res.contents.ncrtc):
            crtc = res.contents.crtcs[i]
            info = xr.XRRGetCrtcInfo(dpy, res, crtc)
            active = bool(info) and info.contents.mode != 0
            if info:
                xr.XRRFreeCrtcInfo(info)
            if not active:
                continue
            n = xr.XRRGetCrtcGammaSize(dpy, crtc)
            if n <= 1:
                continue
            g = xr.XRRAllocGamma(n)
            for ch, arr in enumerate((g.contents.red, g.contents.green, g.contents.blue)):
                m = mult[ch]
                for j in range(n):
                    arr[j] = int(round(65535 * (j / (n - 1.0)) * m))
            xr.XRRSetCrtcGamma(dpy, crtc, g)
            xr.XRRFreeGamma(g)
            done += 1
        xr.XRRFreeScreenResources(res)
        x11.XSync(dpy, 0)
    finally:
        x11.XCloseDisplay(dpy)
    return done


if __name__ == "__main__":
    import sys
    print(apply_kelvin(int(sys.argv[1]) if len(sys.argv) > 1 else NORMAL_K), "display(s) set")
