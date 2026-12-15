#!/usr/bin/env python3
"""Probe 5: checkbox toggling, field editing details, Ok activation."""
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
    d = (x.astype(int) - y.astype(int)).sum(axis=2)
    ys, xs = np.nonzero(d)
    return None if not len(xs) else [int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max()), int(len(xs))]


def step(act, tag, want="dialog"):
    global prev
    st, x = xyp.do(W, act, settle=2.6, tag=tag)
    bb = bbox(x, prev)
    log.append({"step": tag, "state": list(st), "bbox": bb})
    print(f"{tag:22s} {st} bbox={bb}", flush=True)
    if bb:
        xyp.keep(tag, f"/tmp/opencode/xyplan_lab/shots/KEEP_{tag}.png")
    if want and st[0] != want:
        json.dump(log, open("/tmp/opencode/xyplan_lab/probe5.json", "w"), indent=1)
        print("state left dialog", flush=True); sys.exit(1)
    prev = x


step(("key", "Tab"), "tab1")                       # -> Generator checkboxes
step(("key", "space"), "gen_space1")               # toggle Adjust checksum?
step(("key", "Down"), "gen_down")                  # move to Mix up
step(("key", "space"), "gen_space2")               # toggle Mix up?
step(("key", "Tab"), "tab2")                       # -> Viewer checkboxes
step(("key", "space"), "view_space1")
step(("key", "Tab"), "tab3")                       # -> Ring size
step(("type", "123456"), "ring_long")              # overtyping / max length?
step(("key", "BackSpace"), "ring_bs")
step(("key", "BackSpace"), "ring_bs2")
step(("key", "BackSpace"), "ring_bs3")
step(("type", "7"), "ring_7")
step(("key", "Tab"), "tab4")                       # -> Players
step(("type", "3"), "pl_3")
step(("key", "Return"), "ok_by_return", want=None) # Ok?
print("after Return", xyp.classify_now(W)[0], flush=True)
json.dump(log, open("/tmp/opencode/xyplan_lab/probe5.json", "w"), indent=1)
