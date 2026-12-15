#!/usr/bin/env python3
"""Experiment E1: prove rewind-clamp, identify the .MAP flag words, read
XYPLAN.CFG, and confirm that typed ' ' toggles a check box.

Sequence: A) Random, no toggles  B) Random + Adjust checksum  C) Random + Mix
off  D) Random + Adjust on + Mix off  E) Random + Homes visible on.
"""
import time, json
import xyp6 as X

CFG = "/tmp/opencode/xyplan_lab/XYPLAN.CFG"


def cfg():
    b = open(CFG, "rb").read()
    return [int.from_bytes(b[i:i + 2], "little") for i in range(0, len(b), 2)]


def gen_tab_focus(which):
    """focus a check box in the Options dialog: 'adjust','mix','homes','ring','graphic'"""
    X.key("Tab")                                   # radio -> Generator group
    if which in ("adjust", "mix"):
        if which == "mix":
            X.key("Down")
        return
    X.key("Tab")                                   # -> Viewer group
    order = ["homes", "ring", "graphic"]
    for _ in range(order.index(which)):
        X.key("Down")


def case(stem, type_idx=1, toggles=(), ring=None, players=None):
    if X.state()[0] == "dialog":
        X.key("Escape")
    X.open_options()
    X.keys(*(["Up"] * 12), settle=0.5, tail=1.5)               # clamp -> item 1
    if type_idx > 1:
        X.keys(*(["Down"] * (type_idx - 1)), settle=0.6, tail=1.0)
    for t in toggles:
        gen_tab_focus(t)
        X.type_text(" ")
        time.sleep(0.5)
        if t in ("adjust", "mix"):                            # back to radio-ward path
            if t == "mix":
                X.key("Up")
    if ring is not None or players is not None:
        # walk to Ring: Tab (Generator) -> Tab (Viewer) -> Tab (Ring)
        X.key("Tab"); X.key("Tab")
        if X.state()[1] != "options":
            raise AssertionError(X.state())
        if ring is not None:
            X.keys(*(["BackSpace"] * 5), settle=0.4, tail=1.0)
            X.type_text(str(ring))
        X.key("Tab")
        if players is not None:
            X.keys(*(["BackSpace"] * 4), settle=0.4, tail=1.0)
            X.type_text(str(players))
    X.key("Return")                                            # Ok
    X.gen_menu()
    X.key("Down")
    want = ("menu", "generator", 1)
    got = X.state()
    if got[:2] != ("menu", "generator"):
        raise AssertionError(got)
    X.key("Return", settle=4.5)
    st = X.state()
    X.snap(f"{X.SHOTS}/e1_{stem}_viewer.png")
    X.to_text()
    p = X.save_map(stem)
    d, h = X.export_dat()
    m = X.read_map(p)
    g = X.geo(m["pts"])
    rec = {"stem": stem, "want_type": type_idx, "ring": ring, "players": players,
           "toggles": list(toggles), "size": m["size"], "hdr_len": m["hdr_len"],
           "hdr": m["hdr"], "viewer_state": list(st), "cfg": cfg(),
           "homes": X.read_homes(h), "sumX": g["sumX"], "sumY": g["sumY"]}
    X.log(f"CASE {stem} type={type_idx} toggles={list(toggles)}",
          f"MAP {m['size']}B hdr={m['hdr']} cfg={cfg()} sums=({g['sumX']},{g['sumY']})")
    print(json.dumps(rec), flush=True)
    return rec


X.experiment("E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, "
             "переключение чекбоксов пробелом")
print("CFG start", cfg(), flush=True)
X.log("start", f"CFG={cfg()}", "состояние настроек до эксперимента")
R = []
R.append(case("E1A"))
R.append(case("E1B", toggles=("adjust",)))
R.append(case("E1C", toggles=("mix",)))
R.append(case("E1D", toggles=("adjust", "mix")))
R.append(case("E1E", toggles=("homes",)))
json.dump(R, open("/tmp/opencode/xyplan_lab/e1.json", "w"), indent=1)
print("CFG end", cfg(), flush=True)
