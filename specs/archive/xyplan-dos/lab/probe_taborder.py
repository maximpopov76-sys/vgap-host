#!/usr/bin/env python3
"""Probe 4: full keyboard map of the "XYPlan options" dialog.

For each of 12 Tab stops we try, one key per step (state re-verified each time):
  digit '5', Up, Down, Page_Up, space.
Anything that changes the screen is recorded with its pixel bounding box so the
affected control can be identified from the KEEP_*.png screenshots.
Escape at the very end = Cancel (discards, returns to the Generator menu).
"""
import numpy as np, xyp, json, sys

W = xyp.restart()
st, a = xyp.classify_now(W)
if st[0] == "splash":
    st, a = xyp.k(W, "Return", ("menu", "file", 0), tag="r_boot")
st, a = xyp.k(W, "Left", ("menu", "generator", 0), tag="r_gen")
st, a = xyp.k(W, "Return", ("dialog", "options"), tag="r_opt")
prev = a
log = []


def bbox(x, y):
    if x.shape != y.shape:
        return "SHAPE"
    d = (x.astype(int) - y.astype(int)).sum(axis=2)
    ys, xs = np.nonzero(d)
    return None if not len(xs) else [int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max()), int(len(xs))]


def step(act, tag, must_dialog=True):
    global prev
    st, x = xyp.do(W, act, settle=2.6, tag=tag)
    bb = bbox(x, prev)
    entry = {"step": tag, "state": list(st), "bbox": bb}
    log.append(entry)
    print(f"{tag:24s} {st} bbox={bb}", flush=True)
    if bb:
        xyp.keep(tag, f"/tmp/opencode/xyplan_lab/shots/KEEP_{tag}.png")
    if must_dialog and st[0] != "dialog":
        print("LEFT DIALOG, stop", flush=True)
        json.dump(log, open("/tmp/opencode/xyplan_lab/probe4.json", "w"), indent=1)
        sys.exit(1)
    prev = x
    return bb


for n in range(1, 13):
    step(("key", "Tab"), f"tab{n}")
    step(("type", "5"), f"tab{n}_d5")
    step(("key", "Down"), f"tab{n}_down")
    step(("key", "Page_Up"), f"tab{n}_pgup")

step(("key", "Escape"), "esc_cancel", must_dialog=False)
json.dump(log, open("/tmp/opencode/xyplan_lab/probe4.json", "w"), indent=1)
print("done", flush=True)
