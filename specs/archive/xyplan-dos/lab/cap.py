#!/usr/bin/env python3
"""Flicker-free DOSBox screen capture.

`scrot -u` returns STALE frames for the DOSBox window (it renders through
OpenGL and the compositor pixmap is not always updated) - this was the root
cause of wrong "nothing happens" readings. Xlib GetImage reads the window
directly and always shows the current emulated screen.
"""
import numpy as np
from PIL import Image
from Xlib import X, display
import subprocess


def _ids():
    return subprocess.run(["xdotool", "search", "--name", "DOSBox"],
                          capture_output=True, text=True).stdout.split()


class Cap:
    """Ленивый: import работает и при выключенном DOSBox, окно находится при
    первом реальном снимке."""

    def __init__(self):
        self.d = display.Display()
        self.wid = None
        self.w = None

    def find(self):
        for wid in _ids():
            w = self.d.create_resource_object("window", int(wid))
            try:
                nm = w.get_wm_name() or ""
            except Exception:
                continue
            if "DOSBox" in nm:
                self.wid = int(wid)
                self.w = w
                return self.wid
        raise RuntimeError("DOSBox window not found (запусти lab/setup.sh)")

    def grab(self):
        if self.w is None:
            self.find()
        for attempt in (0, 1):
            try:
                g = self.w.get_geometry()
                img = self.w.get_image(0, 0, g.width, g.height, X.ZPixmap, 0xffffffff)
                b = np.frombuffer(img.data, dtype=np.uint8).reshape(g.height, g.width, 4)
                return b[:, :, :3][:, :, ::-1].copy()          # BGRA -> RGB
            except Exception:
                if attempt:
                    raise
                self.w = None
                self.find()

    def png(self, path):
        Image.fromarray(self.grab()).save(path)
        return path


if __name__ == "__main__":
    c = Cap()
    a = c.grab()
    print("window", hex(c.wid), "frame", a.shape, "mean", round(float(a.mean()), 1))
    c.png("/tmp/opencode/xyplan_lab/shots/cap_test.png")
