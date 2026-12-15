#!/usr/bin/env python3
"""XYPlan (DOSBox) UI driver. Deterministic: always open menus from a CLEAN main
desktop (no menu/dialog), so menu highlight resets to first item.
keys: xdotool key --window (SendEvent). viewer exit: double mouse click --window.
shots: windowactivate + scrot -u. state: brightness (text>60, gfx<60).
"""
import subprocess, time, sys, shutil
from PIL import Image

LAB = "/tmp/opencode/xyplan_lab"
W = open(f"{LAB}/winid").read().strip()

def send(*keys, delay=0.6):
    for k in keys:
        subprocess.run(["xdotool", "key", "--window", W, k], check=True)
        time.sleep(delay)

def snap(name):
    p = f"{LAB}/shots/{name}.png"
    subprocess.run(["xdotool", "windowactivate", "--sync", W], check=True)
    subprocess.run(["scrot", "-u", p], check=True)
    return p

def bright(p):
    im = Image.open(p).convert("L")
    px = list(im.getdata())
    return sum(px) / len(px)

def mode():
    return "text" if bright(snap("_state")) > 60 else "gfx"

def exit_viewer():
    subprocess.run(["xdotool", "mousemove", "--window", W, "483", "461"], check=True)
    time.sleep(0.2)
    subprocess.run(["xdotool", "click", "--window", W, "1"], check=True)
    time.sleep(0.4)
    subprocess.run(["xdotool", "click", "--window", W, "1"], check=True)
    time.sleep(1.0)
    # now Generator menu is open; close it to reach clean main
    send("Escape", delay=0.8)

def ensure_text(tries=5):
    for _ in range(tries):
        if mode() == "text":
            return True
        exit_viewer()
    return mode() == "text"

def ensure_gfx(tries=15):
    for _ in range(tries):
        if mode() == "gfx":
            return True
        time.sleep(0.4)
    return mode() == "gfx"

def open_options():
    assert ensure_text(), "not text"
    send("alt+f", delay=0.7); send("Right", delay=0.7); send("Return", delay=1.0)

def set_type(delta):
    if delta > 0: send(*(["Down"] * delta), delay=0.4)
    elif delta < 0: send(*(["Up"] * -delta), delay=0.4)

def ok_options():
    send("shift+Tab", "shift+Tab", "shift+Tab", delay=0.4)
    send("Return", delay=1.0)   # Ok -> clean main

def generate_and_view():
    send("alt+f", delay=0.7); send("Right", delay=0.7)
    send("Down", delay=0.5); send("Return", delay=0.6)
    assert ensure_gfx(), "viewer did not appear"
    time.sleep(0.4)

def export_dat(dest):
    assert ensure_text(), "not text"
    send("alt+f", delay=0.7)
    send("Down", "Down", "Down", "Down", delay=0.4)
    send("Return", delay=1.0)
    shutil.copy(f"{LAB}/XYPLAN.DAT", dest)

def do_type(cur, target, name):
    open_options()
    set_type(target - cur)
    ok_options()
    generate_and_view()
    snap(f"view_{name}")
    exit_viewer()
    export_dat(f"{LAB}/maps/t{name}.dat")
    return target

if __name__ == "__main__":
    cur = int(sys.argv[1])
    for arg in sys.argv[2:]:
        t, name = arg.split(":")
        cur = do_type(cur, int(t), name)
        print("done", name, flush=True)
