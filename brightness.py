"""The screen's real backlight, through /sys/class/backlight.

Writing there normally needs root; setup-netbook.sh adds a udev rule that lets the "video" group do it."""
import json
import os

SYS = "/sys/class/backlight"
MIN = 5                     # percent; the slider never goes fully dark
FLOOR = 0.012               # share of full power at 0 %, so the lowest step still glows


class Backlight:
    def __init__(self, root, sys_dir=SYS):
        self.file, self.sys = os.path.join(root, "brightness.json"), sys_dir
        self.percent = None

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

    def view(self):
        path, top = self._device()
        if not path:
            return {"ok": False, "error": "This screen's brightness can't be controlled"}
        if not os.access(path, os.W_OK):
            return {"ok": False, "error": "The sign isn't allowed to change the backlight (run setup-netbook.sh again)"}
        if self.percent is None:
            with open(path) as f:
                share = int(f.read()) / top
            self.percent = max(MIN, min(100, round(100 * max(0.0, (share - FLOOR) / (1 - FLOOR)) ** 0.5)))
        return {"ok": True, "percent": self.percent, "min": MIN}

    def set(self, percent, save=False):
        """Eyes judge light on a curve, so the slider does too: 50 looks like half, though it is about a quarter of the power."""
        p = max(MIN, min(100, int(round(float(percent)))))
        path, top = self._device()
        if path:
            with open(path, "w") as f:
                f.write(str(round(top * (FLOOR + (1 - FLOOR) * (p / 100) ** 2))))
            self.percent = p
            if save:
                with open(self.file + ".tmp", "w") as f:
                    json.dump({"percent": p}, f)
                os.replace(self.file + ".tmp", self.file)
        return self.view()
