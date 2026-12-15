#!/usr/bin/env python3
"""Записывает case.json для первого эталонного набора t02_spiral_default."""
import json, math, struct

LAB = "/tmp/opencode/xyplan_lab"


def read_map(path):
    b = open(path, "rb").read()
    hdr_len = 32
    hdr = list(struct.unpack_from("<16H", b, 0))
    pts = [struct.unpack_from("<HH", b, hdr_len + 4 * i) for i in range(500)]
    return {"hdr": hdr, "pts": pts, "trailer": b[hdr_len + 500 * 4:]}


def read_dat(path):
    b = open(path, "rb").read()
    return [struct.unpack_from("<HHH", b, 6 * i) for i in range(len(b) // 6)]


def read_homes(path):
    return [int(x) for x in open(path).read().split()]


def geo(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return {"n": len(pts), "sumX": sum(xs), "sumY": sum(ys), "minX": min(xs),
            "maxX": max(xs), "minY": min(ys), "maxY": max(ys),
            "cx": round(sum(xs) / len(xs), 1), "cy": round(sum(ys) / len(ys), 1)}
OUT = ("/home/max/Coding/VPA/test_host/specs/xyplan-dos/reference/sets/"
       "t02_spiral_default")

m = read_map(f"{LAB}/T02.MAP")
g = geo(m["pts"])
h = read_homes(f"{LAB}/HOMES.LST")
d = read_dat(f"{LAB}/XYPLAN.DAT")
hr = [round(math.dist((2000, 2000), (d[n - 1][0], d[n - 1][1]))) for n in h]

rec = {
    "case": "t02_spiral_default",
    "program": "XYPlan 1.13 (DOS)",
    "made": "2026-12-07 20:12 (прогон с валидным снимком экрана)",
    "settings": {
        "universe_type": 2,
        "type_name": "Spiral",
        "ring_size_ly": m["hdr"][1],
        "players": m["hdr"][2],
        "adjust_checksum": "выкл (дефолт, слово [14]=0)",
        "mix_up_the_numbers": "вкл (дефолт, слово [15]=1)",
        "viewer_flags": {"homes_visible": "выкл", "show_ring_domains": "вкл",
                         "show_graphic": "вкл"},
        "advanced": "нет (тип 2 не имеет advanced-параметров)",
    },
    "how_set": ("Generator>Options (ничего не меняли) > Ok; "
                "Generator>Generate & View; File>Save map = t02; "
                "File>Export map to XYPLAN.DAT"),
    "artifacts": {
        "t02_spiral.map": "2032 B: 32 B заголовок + 500 x (X,Y) u16 LE",
        "t02_spiral.dat": "3000 B: 500 x (X,Y,owner) u16 LE, owner=0",
        "t02_spiral_homes.lst": "54 B: 11 строк, 1-based, CRLF",
        "viewer.png": "кадр VESA 640x480: тип, players, ring, график allocation",
        "dialog_options.png": "кадр диалога настроек перед Ok",
    },
    "map_header_words": m["hdr"],
    "geometry": g,
    "homes_1based": h,
    "home_ring_radius_ly": hr,
    "bmp_export": "НЕ сделан (BMP в этом прогоне не экспортировали) — дополнить",
    "status": "частичный эталон: настройки + .MAP + .dat + homes.lst + кадр viewer, "
              "без .BMP; флаги не варьировались (не найден способ их переключать)",
}
json.dump(rec, open(f"{OUT}/case.json", "w"), ensure_ascii=False, indent=1)
print(json.dumps({k: rec[k] for k in ("map_header_words", "geometry",
                                      "homes_1based", "home_ring_radius_ly")},
                 ensure_ascii=False, indent=1))
