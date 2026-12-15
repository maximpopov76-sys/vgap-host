#!/usr/bin/env python3
"""XYPlan 1.13 (DOSBox) driver v6 — reliable capture (Xlib), single-step UI model.

Verified facts about the program (this session, with flicker-free capture):
  * text UI  = 640x400 frame, keyboard only, mouse is ignored.
  * graphics = 640x480 frame (splash / viewer); viewer exit button (480,465).
  * menu bar File|Generator: Left/Right cycles them, highlight ALWAYS resets to
    item 0. Highlight index is read from the green band (y = 39.5 + 16*idx).
  * Generator: 0 Options, 1 Generate & View, 2 View.
  * File: 0 About, 1 Load map, 2 Save map, 3 Import dat, 4 Export dat,
          5 Export BMP, 6 Exit.
  * Options dialog: focus starts on the Universe-type radio group; Down/Up
    change the type; Tab order is
      radio -> Generator checks -> Viewer checks -> Ring size -> Players ->
      Ok -> Advanced -> Cancel -> (radio)
    digits REPLACE the focused numeric field (BackSpace deletes chars);
    Return = Ok; Escape = Cancel (возврат в меню, откуда открыли диалог).
    НЕ ПРОВЕРЕНО: чем именно переключаются чекбоксы (prob: Space; в прогоне
    20:45-20:52 ни `key space`, ни `type ' '`, ни `+/-` не дали изменения
    пикселей в области скобок -> эксперимент E1 не завершён).
  * `scrot -u` gives stale frames for DOSBox -> use Xlib GetImage (cap.py).
  * DOSBox key queue: one key per step, wait, then verify the screen.
"""
import json, os, shutil, subprocess, sys, time
import numpy as np
from PIL import Image

sys.path.insert(0, "/tmp/opencode/xyplan_lab")
from cap import Cap

LAB = "/tmp/opencode/xyplan_lab"
SHOTS = f"{LAB}/shots"
MAPS = f"{LAB}/maps"
SETS = "/home/max/Coding/VPA/test_host/specs/xyplan-dos/reference/sets"
LOGFILE = "/home/max/Coding/VPA/test_host/specs/xyplan-dos/RESEARCH_LOG.md"
STEP = 2.5

_ctx = {"experiment": "-"}


def experiment(name):
    """label the following log lines"""
    _ctx["experiment"] = name
    with open(LOGFILE, "a") as f:
        f.write(f"\n**=== {name} ===**\n\n")
    return name


def log(action, result, note=""):
    line = f"{time.strftime('%H:%M:%S')} | {_ctx['experiment']} | {action} | {result}"
    if note:
        line += f" | {note}"
    with open(LOGFILE, "a") as f:
        f.write(line + "\n")
    return line


def log_file(path, label=""):
    import hashlib
    b = open(path, "rb").read()
    return log(label or os.path.basename(path),
               f"{len(b)} B, md5 {hashlib.md5(b).hexdigest()[:12]}")

TYPES = [None, "Random", "Spiral", "Circle", "Star clusters", "Artificial",
         "Branch", "Domains", "Cirrus", "Ripples", "Honeycomb", "Round dance"]
TAG = [None, "random", "spiral", "circle", "clusters", "artificial", "branch",
       "domains", "cirrus", "ripples", "honeycomb", "rounddance"]
FILE_ITEMS = ["about", "load", "save", "import", "export_dat", "export_bmp", "exit"]
GEN_ITEMS = ["options", "gen_view", "view"]

_c = Cap()


def _wid():
    if _c.wid is None:
        _c.find()
    return str(_c.wid)


def screen():
    return _c.grab()


def snap(path):
    Image.fromarray(screen()).save(path)
    return path


def _maxrun(mask):
    best = cur = 0
    for v in mask:
        cur = cur + 1 if v else 0
        best = max(best, cur)
    return best


def state(a=None):
    if a is None:
        a = screen()
    h, w = a.shape[0], a.shape[1]
    if w == 640 and h == 480:
        # graphics: splash has the light title band, viewer is mostly black
        return ("viewer", None) if float(a.mean()) < 20 else ("splash", None)
    if w != 640 or h != 400:
        return ("other", (w, h))
    grn = (a[:, :, 0] == 0) & (a[:, :, 1] == 170) & (a[:, :, 2] == 0)
    cyan = int(((a[:, :, 0] == 0) & (a[:, :, 1] == 170) & (a[:, :, 2] == 170)).sum())
    if float(a[0:12].mean()) < 40 and cyan == 0:
        return ("dos", None)
    file_active = grn[0:14, 0:50].mean() > 0.5
    gen_active = grn[0:14, 52:140].mean() > 0.5
    rows = [i for i in range(20, 150) if _maxrun(grn[i, 0:320]) >= 90]
    if rows and (file_active or gen_active):
        idx = max(round((float(np.mean(rows)) - 39.5) / 16), 0)
        return ("menu", "generator" if gen_active else "file", idx)
    if cyan > 20000:
        return ("dialog", "options")
    g170 = (a == 170).all(axis=2)
    if any(_maxrun(g170[i]) >= 300 for i in range(120, 300)):
        return ("dialog", "plain")
    return ("desktop", None)


def options_state(a=None):
    """read the Options dialog controls: type index, checkboxes.

    ВНИМАНИЕ (проверено 20:52): детектор НЕ откалиброван — даёт инвертированный
    номер типа после Down/Up и ложные значения чекбоксов, когда фокус (инверсный
    курсор-блок) стоит в скобках. Использовать только как эвристику; истина —
    заголовок сохранённого .MAP (`read_map`), который пишется в конце кейса.
    Калибровать по кадрам: ( ) 1..11 в x 40..58, строки y=68+16*i; скобки
    Generator x 238..250 (строки 82..94 adjust, 98..110 mix), Viewer x 438..450
    (82..94 homes, 98..110 ring, 114..126 graphic).
    """
    if a is None:
        a = screen()
    dark = lambda x0, x1, y0, y1: int((a[y0:y1, x0:x1].sum(axis=2) < 300).sum())
    ink = lambda x0, x1, y0, y1: int((a[y0:y1, x0:x1].sum(axis=2) < 450).sum())
    res = {}
    # universe type: the selected row carries '*' inside the brackets
    best, bi = -1, 1
    for i in range(11):
        y = 66 + 16 * i + 2
        v = ink(42, 58, y, y + 14)
        if v > best:
            best, bi = v, i + 1
    res["type"] = bi
    res["checks"] = {"adjust": dark(238, 250, 80, 94) > 18,
                     "mix": dark(238, 250, 96, 110) > 18,
                     "homes": dark(438, 450, 80, 94) > 18,
                     "ring": dark(438, 450, 96, 110) > 18,
                     "graphic": dark(438, 450, 112, 126) > 18}
    return res


def key(k, settle=STEP):
    subprocess.run(["xdotool", "key", "--window", _wid(), k], check=True)
    time.sleep(settle)
    st = state()
    log(f"key {k}", str(st))
    return st


def keys(*ks, settle=0.8, tail=STEP):
    for k in ks:
        subprocess.run(["xdotool", "key", "--window", _wid(), k], check=True)
        time.sleep(settle)
    time.sleep(tail)
    st = state()
    log("keys " + " ".join(ks) + f" (x{len(ks)})", str(st))
    return st


def type_text(s, settle=STEP):
    subprocess.run(["xdotool", "type", "--window", _wid(), "--delay", "90", s], check=True)
    time.sleep(settle)
    st = state()
    log(f"type {s!r}", str(st))
    return st


def click(x, y, n=3, settle=STEP):
    subprocess.run(["xdotool", "mousemove", "--window", _wid(), str(x), str(y)], check=True)
    time.sleep(0.3)
    for _ in range(n):
        subprocess.run(["xdotool", "click", "--window", _wid(), "1"], check=True)
        time.sleep(0.45)
    time.sleep(settle)
    st = state()
    log(f"click {x},{y} x{n}", str(st))
    return st


def want(st, *w):
    if not any(st[:len(x)] == x for x in w):
        log("ASSERT", f"got {st}, want {w}", "drift")
        raise AssertionError(f"state {st}, want {w}")
    return st


# ---------------- high level ----------------

def boot():
    """fresh XYPlan -> text desktop with menus available"""
    if state()[0] == "splash":
        want(key("Return"), ("menu", "file", 0))


def gen_menu():
    st = state()
    if st[0] == "splash":
        boot(); st = state()
    while st[:2] != ("menu", "generator"):
        if st[0] == "menu":
            st = want(key("Left"), ("menu", "generator", 0))
        elif st[0] == "dialog":
            raise RuntimeError("dialog open")
        elif st[0] == "viewer":
            st = want(click(480, 465), ("menu", "generator", 1))
            st = want(key("Up"), ("menu", "generator", 0))
        else:
            st = want(key("alt+f"), ("menu", "file", 0))
            st = want(key("Left"), ("menu", "generator", 0))
    return st


def open_options():
    gen_menu()
    want(key("Return"), ("dialog", "options"))
    return options_state()


def set_options(target, ring=None, players=None, checks=None, tabs_from=0):
    """assume Options dialog is open; returns the parsed dialog state.

    Focus order: radio(0) -> Generator checks(1) -> Viewer checks(2) ->
    Ring(3) -> Players(4) -> Ok(5) -> Advanced(6) -> Cancel(7).
    Caller must know the current stop; we always start from the radio group by
    re-opening the dialog when unsure.
    """
    cur = options_state()
    delta = target - cur["type"]
    if delta:
        keys(*(["Down"] * delta if delta > 0 else ["Up"] * -delta), settle=0.7)
    cur = options_state()
    assert cur["type"] == target, f"type now {cur['type']} want {target}"
    # checkboxes: walk radio -> Generator -> Viewer, toggling with Space
    if checks:
        want(key("Tab"), ("dialog", "options"))                       # -> Generator
        for name in ("adjust", "mix"):
            if checks.get(name) is not None:
                cur = options_state()
                if cur["checks"][name] != checks[name]:
                    type_text(" ")                                     # Space via type
                    cur = options_state()
                    assert cur["checks"][name] == checks[name], name
                if name == "adjust":
                    want(key("Down"), ("dialog", "options"))
        want(key("Tab"), ("dialog", "options"))                       # -> Viewer
        for name in ("homes", "ring", "graphic"):
            if checks.get(name) is not None:
                cur = options_state()
                if cur["checks"][name] != checks[name]:
                    type_text(" ")
                    cur = options_state()
                    assert cur["checks"][name] == checks[name], name
                if name in ("homes", "ring"):
                    want(key("Down"), ("dialog", "options"))
    if ring is not None or players is not None:
        want(key("Tab"), ("dialog", "options"))                       # -> Ring
        if ring is not None:
            keys(*(["BackSpace"] * 5), settle=0.5, tail=1.0)
            type_text(str(ring))
        want(key("Tab"), ("dialog", "options"))                       # -> Players
        if players is not None:
            keys(*(["BackSpace"] * 4), settle=0.5, tail=1.0)
            type_text(str(players))
    return options_state()


def ok_options():
    want(key("Return"), ("menu", "generator", 0))


def generate_view():
    """Generator menu -> viewer; returns the viewer frame"""
    gen_menu()
    want(key("Down"), ("menu", "generator", 1))
    want(key("Return", settle=4.0), ("viewer", None))
    return screen()


def to_text():
    st = click(480, 465)
    if st[0] == "viewer":
        st = click(480, 465)
    return st


def file_item(name, settle=STEP):
    idx = FILE_ITEMS.index(name)
    st = state()
    if st[0] == "viewer":
        st = to_text()
    if st[:2] != ("menu", "file"):
        st = want(key("Left"), ("menu", "file", 0))
    while state()[2] < idx:
        key("Down", settle=0.9)
    want(state(), ("menu", "file", idx))
    st = key("Return", settle=settle)
    if name == "save":
        want(st, ("dialog", "plain"))
    else:
        want(st, ("menu", "file", idx))
    return st


def save_map(stem):
    file_item("save")
    want(state(), ("dialog", "plain"))
    keys(*(["BackSpace"] * 12), settle=0.4, tail=1.0)
    type_text(stem)
    st = key("Return", settle=3.0)
    want(st, ("menu", "file", 2))
    return f"{LAB}/{stem.upper()}.MAP"


def export_dat():
    file_item("export_dat", settle=2.5)
    return f"{LAB}/XYPLAN.DAT", f"{LAB}/HOMES.LST"


def export_bmp(stem):
    file_item("export_bmp")
    want(state(), ("dialog", "plain"))
    keys(*(["BackSpace"] * 12), settle=0.4, tail=1.0)
    type_text(stem)
    st = key("Return", settle=2.5)
    return f"{LAB}/{stem.upper()}.BMP"


# ---------------- formats ----------------

def read_map(path):
    """Read XYPlan .MAP: 32 B header + 500 XY + optional type-specific trailer."""
    b = open(path, "rb").read()
    hdr_len = 32
    points_end = hdr_len + 500 * 4
    hdr = list(struct_unpack("<16H", b[:hdr_len])) if len(b) >= hdr_len else []
    pts = [tuple(int(v) for v in np.frombuffer(b, dtype="<u2", count=2,
                                               offset=hdr_len + 4 * i))
           for i in range(500)] if len(b) >= points_end else []
    trailer = b[points_end:]
    trailer_words = [int.from_bytes(trailer[i:i + 2], "little")
                     for i in range(0, len(trailer) - 1, 2)]
    return {"file": os.path.basename(path), "size": len(b), "hdr_len": hdr_len,
            "hdr": hdr, "pts": pts, "points_end": points_end,
            "trailer_len": len(trailer), "trailer_raw_hex": trailer.hex(" "),
            "trailer_words_u16_le": trailer_words}


def struct_unpack(fmt, data):
    import struct
    return list(struct.unpack(fmt, data))


def read_dat(path):
    b = open(path, "rb").read()
    recs = np.frombuffer(b, dtype="<u2").reshape(-1, 3)
    return [tuple(int(v) for v in r) for r in recs]


def read_homes(path):
    return [int(x) for x in open(path).read().replace(",", " ").split()]


def geo(pts):
    # int(): значения из np.frombuffer — uint16, сумма по 500 планетам
    # переполняется (994649 -> 11609); переводим в python-int заранее
    xs = [int(p[0]) for p in pts]; ys = [int(p[1]) for p in pts]
    return {"n": len(pts), "sumX": sum(xs), "sumY": sum(ys),
            "minX": min(xs), "maxX": max(xs), "minY": min(ys), "maxY": max(ys),
            "cx": round(sum(xs) / len(xs), 1), "cy": round(sum(ys) / len(ys), 1)}
