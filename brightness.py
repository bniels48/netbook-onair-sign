"""The screen's real backlight.

Two ways to reach it. Most laptops: /sys/class/backlight, which the "video" group may write thanks to a udev rule from
setup-netbook.sh. Acer Aspire One AOA150: the panel ignores that and follows its embedded controller, which has ten levels
and is reached through a small root helper (doorsign-backlight)."""
import json
import os
import subprocess
import threading

SYS = "/sys/class/backlight"
HELPER = "/usr/local/sbin/doorsign-backlight"
FLOOR = 0.012               # share of full power at 0 %, so the lowest step still glows


def helper(*args):
    r = subprocess.run(["sudo", "-n", HELPER, *args], capture_output=True, text=True, timeout=10)
    if r.returncode:
        raise OSError((r.stderr.strip().splitlines() or ["helper failed"])[-1])
    return int(r.stdout)


def is_aoa150():
    try:
        with open("/sys/class/dmi/id/product_name") as f:
            return f.read().strip() == "AOA150"
    except OSError:
        return False


class Backlight:
    def __init__(self, root, sys_dir=SYS, controller=None, run=helper):
        self.file, self.sys, self.run = os.path.join(root, "brightness.json"), sys_dir, run
        self.ec = is_aoa150() if controller is None else controller
        self.percent, self.lock = None, threading.Lock()

    @property
    def min(self):                       # the slider never goes fully dark
        return 10 if self.ec else 5

    def _device(self):
        for n in sorted(os.listdir(self.sys)) if os.path.isdir(self.sys) else []:
            d = os.path.join(self.sys, n)
            try:
                with open(os.path.join(d, "max_brightness")) as f:
                    top = int(f.read())
                if top > 0:
                    return os.path.join(d, "brightness"), top
            except (OSError, ValueError):
                continue
        return None, 0

    def start(self):
        """Put the saved level back after a restart."""
        try:
            with open(self.file) as f:
                self.set(json.load(f)["percent"])
        except Exception:
            pass

    def _read(self):
        if self.ec:
            return (self.run("get") + 1) * 10
        path, top = self._device()
        if not path:
            raise OSError("This screen's brightness can't be controlled")
        if not os.access(path, os.W_OK):
            raise OSError("The sign isn't allowed to change the backlight (run setup-netbook.sh again)")
        with open(path) as f:
            share = int(f.read()) / top
        return max(self.min, min(100, round(100 * max(0.0, (share - FLOOR) / (1 - FLOOR)) ** 0.5)))

    def view(self):
        try:
            with self.lock:
                self.percent = self._read()
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "percent": self.percent, "min": self.min, "step": 10 if self.ec else 1}

    def set(self, percent, save=False):
        p = max(self.min, min(100, int(round(float(percent)))))
        with self.lock:
            if self.ec:
                p = max(1, round(p / 10)) * 10
                self.run("set", str(p // 10 - 1))
            else:
                path, top = self._device()
                if not path:
                    raise OSError("This screen's brightness can't be controlled")
                # eyes judge light on a curve, so the slider does too: 50 looks like half, though it's a quarter of the power
                with open(path, "w") as f:
                    f.write(str(round(top * (FLOOR + (1 - FLOOR) * (p / 100) ** 2))))
            self.percent = p
            if save:
                with open(self.file + ".tmp", "w") as f:
                    json.dump({"percent": p}, f)
                os.replace(self.file + ".tmp", self.file)
        return {"ok": True, "percent": p, "min": self.min, "step": 10 if self.ec else 1}
